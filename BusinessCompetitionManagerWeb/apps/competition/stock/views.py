"""股票 API：行情与交易 + 快照/增量同步协议。路由见 urls.py；
错误响应统一 ``{'code', 'message', 'details'}``。

权限：
- 读行情/持仓/委托/资金 = 任何比赛成员（本公司数据队长与队员都能看）；
- 下单/撤单 = 所辖公司的管理员（其 COMPANY 账户，需 ``act.companies``）、
  本队队长（本公司 COMPANY 账户，按业务规则不依赖 ``act.companies``），或本人 USER 账户；
- advance = 超级管理员（apps.common.authority.can_manage_competition）。
"""

from decimal import Decimal, InvalidOperation

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.authority import (
    can_manage_competition,
    can_read_competition,
    user_operable_company_ids,
)
from apps.common.capabilities import has_capability
from apps.competition.audit import services as audit_services

from . import scheduling
from .engine import (
    StockError,
    effective_pe,
    random_pe,
    resolve_effective_pbs,
    resolve_field_value_map,
    resolve_field_value_or_default,
    round2,
)
from .models import (
    Stock, StockCandle, StockFundsAccount, StockHolding, StockOrder,
)
from .services import (
    account_owned_by_user,
    build_last_candle_map,
    build_pe_field_options,
    build_sync_payload,
    owner_account_q,
    serialize_account,
    serialize_candle,
    serialize_holding,
    serialize_order,
    serialize_stock_detail,
    serialize_stock_thin,
)
from apps.common.errors import api_error

# 委托最小值：price/quantity min_value=0.0001
DECIMAL_MIN = Decimal('0.0001')


def _error(message, code=400, details=''):
    """统一业务错误响应（{'code','message','details'}）。"""
    return api_error(message, code, details)


# 读权限统一走 apps.common.authority.can_read_competition
_require_member = can_read_competition


def _pagination(request, default_size=50, max_size=500):
    """薄分页（?page&pageSize；表格 50/页）。"""
    try:
        page = max(1, int(request.query_params.get('page', 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = int(request.query_params.get('pageSize', default_size))
    except (TypeError, ValueError):
        page_size = default_size
    page_size = max(1, min(max_size, page_size))
    return page, page_size, (page - 1) * page_size


def _page_envelope(items, total, page, page_size):
    return {'items': items, 'total': total, 'page': page, 'pageSize': page_size}


def _stock_operable_company_ids(user, cid) -> set:
    """股票写操作可用的公司范围。

    管理员按能力矩阵 ``act.companies`` 取所辖/本队公司；参赛代表没有该能力，
    但队长可以操作本队公司的股票账户（业务规则，不依赖能力矩阵）。
    """
    ids = user_operable_company_ids(user, cid)
    if not ids:
        return set()
    if has_capability(user, 'act.companies', cid):
        return ids
    from apps.global_.teams.models import Team

    return {
        int(company_id)
        for company_id in Team.objects.filter(
            competition_id=cid, captain=user,
        ).values_list('company_id', flat=True)
        if company_id
    }


def _parse_decimal(raw, field, *, min_value=None):
    """金额/数量入参解析（Decimal 口径，拒绝非法值）。"""
    if raw is None or raw == '':
        raise StockError(f'缺少参数 {field}')
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        raise StockError(f'{field} 不是合法数值') from None
    if not value.is_finite():
        raise StockError(f'{field} 不是合法数值')
    if min_value is not None and value < min_value:
        raise StockError(f'{field} 不能小于 {min_value}')
    return value


class StockListView(APIView):
    """GET /stock/stocks —— 股票列表（薄字段，``?page&pageSize`` 分页）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        page, page_size, offset = _pagination(request)
        qs = Stock.objects.all().order_by('code')
        total = qs.count()
        rows = list(qs[offset:offset + page_size])
        candle_map = build_last_candle_map([s.id for s in rows])
        items = [
            serialize_stock_thin(
                s, float(candle_map[s.id].change_pct) if s.id in candle_map else 0.0,
            )
            for s in rows
        ]
        return Response(_page_envelope(items, total, page, page_size))

    def post(self, request, cid):
        """新增股票（超级管理员）：code/name 必填，价格与股本用 Decimal。"""
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        stock = Stock()
        try:
            _apply_stock_fields(stock, request.data, creating=True)
        except StockError as exc:
            return _error(str(exc))
        if Stock.objects.filter(code=stock.code).exists():
            return _error(f'股票代码 {stock.code} 已存在')
        stock.save()
        return Response(_serialize_stock_admin(stock), status=status.HTTP_201_CREATED)


class StockDetailView(APIView):
    """GET /stock/stocks/{code} —— 详情（含指标全字段）；PATCH/DELETE —— 维护（超级管理员）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, code):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        stock = Stock.objects.filter(code=code).first()
        if stock is None:
            return _error('股票不存在', 404)
        field_map = resolve_field_value_map(cid)
        pb_map = resolve_effective_pbs([stock])
        candle = build_last_candle_map([stock.id]).get(stock.id)
        return Response(serialize_stock_detail(
            stock, field_map=field_map, pb_map=pb_map, candle=candle,
        ))

    def patch(self, request, cid, code):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        stock = Stock.objects.filter(code=code).first()
        if stock is None:
            return _error('股票不存在', 404)
        try:
            _apply_stock_fields(stock, request.data, creating=False)
        except StockError as exc:
            return _error(str(exc))
        if 'code' in request.data and Stock.objects.filter(code=stock.code).exclude(pk=stock.pk).exists():
            return _error(f'股票代码 {stock.code} 已存在')
        stock.save()
        return Response(_serialize_stock_admin(stock))

    def delete(self, request, cid, code):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        stock = Stock.objects.filter(code=code).first()
        if stock is None:
            return _error('股票不存在', 404)
        # 有挂单或持仓拒绝删除
        if StockOrder.objects.filter(stock=stock).exists():
            return _error('该股票存在委托单，不能删除')
        if StockHolding.objects.filter(stock=stock).exists():
            return _error('该股票存在持仓，不能删除')
        stock.delete()
        return Response({'ok': True})


class PeFieldOptionsView(APIView):
    """GET /stock/pe-field-options —— 行业 PE 多选候选（公司 × 数值型产业字段的当前值）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        return Response({'items': build_pe_field_options()})


class StockCandlesView(APIView):
    """GET K 线（``?fromRound&limit`` keyset 分页）：只取 round > fromRound 的升序前 limit 条，不用 OFFSET。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, code):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        stock = Stock.objects.filter(code=code).first()
        if stock is None:
            return _error('股票不存在', 404)
        try:
            from_round = int(request.query_params.get('fromRound') or 0)
        except (TypeError, ValueError):
            return _error('fromRound 不是合法整数')
        try:
            limit = int(request.query_params.get('limit') or 200)
        except (TypeError, ValueError):
            limit = 200
        limit = max(1, min(2000, limit))

        qs = StockCandle.objects.filter(stock_id=stock.id, round__gt=from_round).order_by('round')
        rows = list(qs[:limit + 1])
        has_more = len(rows) > limit
        rows = rows[:limit]
        return Response({
            'items': [serialize_candle(c, stock_code=stock.code) for c in rows],
            'hasMore': has_more,
            'nextFromRound': rows[-1].round if rows else from_round,
        })


class MarketView(APIView):
    """GET /stock/market —— 市场概览：{round, stockCount, updatedAt}（轻量心跳）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        from django.db.models import Max

        agg = Stock.objects.aggregate(m=Max('round'), u=Max('updated_at'))
        return Response({
            'round': agg['m'] or 0,
            'stockCount': Stock.objects.count(),
            'updatedAt': agg['u'].isoformat() if agg['u'] else None,
        })


def _visible_accounts_q(user, cid):
    owner_q, _ = owner_account_q(user, cid)
    return owner_q


class BookView(APIView):
    """GET /stock/book —— 我的持仓 + 资金账户（owner 匹配 user 或本队/所辖公司）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        owner_q = _visible_accounts_q(request.user, cid)
        accounts = list(StockFundsAccount.objects.filter(owner_q).order_by('id'))
        account_data = []
        for a in accounts:
            field_balance = None
            if a.bind_field_id is not None and a.company_id is not None:
                field_balance = resolve_field_value_or_default(a.company_id, a.bind_field_id)
            account_data.append(serialize_account(a, field_balance=field_balance))

        holdings = list(
            StockHolding.objects.select_related('stock')
            .filter(funds_account__in=[a.id for a in accounts] or [-1])
            .order_by('id')
        )
        holding_data = [
            serialize_holding(
                h,
                stock_code=h.stock.code,
                stock_name=h.stock.name,
                current_price=h.stock.current_price,
            )
            for h in holdings
        ]
        return Response({'accounts': account_data, 'holdings': holding_data})


def _resolve_order_account(user, cid, stock, explicit_id):
    """解析下单资金账户（下单体只有 {code, side, price, quantity}）：显式 fundsAccountId
    （仍校验归属）→ 本人可操作公司的 COMPANY 账户（管理员需 ``act.companies``；
    队长按业务规则可用本队公司账户）→ 本人 USER。
    """
    if explicit_id is not None:
        account = StockFundsAccount.objects.filter(pk=explicit_id).first()
        if account is None:
            raise StockError('资金账户不存在', code=404, status_code=404)
        return account
    company_ids = _stock_operable_company_ids(user, cid)
    if company_ids:
        company_accounts = StockFundsAccount.objects.filter(owner_type='COMPANY')
        if '*' not in company_ids:
            company_accounts = company_accounts.filter(company_id__in=company_ids)
        account = company_accounts.order_by('id').first()
        if account is not None:
            return account
    account = (
        StockFundsAccount.objects
        .filter(owner_type='USER', user_id=user.id)
        .order_by('id').first()
    )
    if account is not None:
        return account
    raise StockError('没有可用的资金账户')


class OrderListCreateView(APIView):
    """GET /stock/orders —— 我的委托（?status 分页）；POST —— 下单（校验现金/持仓）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        owner_q, _ = owner_account_q(request.user, cid)
        qs = StockOrder.objects.select_related('stock').filter(
            funds_account__in=StockFundsAccount.objects.filter(owner_q),
        )
        status_filter = (request.query_params.get('status') or '').strip().upper()
        if status_filter:
            qs = qs.filter(status=status_filter)
        page, page_size, offset = _pagination(request)
        total = qs.count()
        rows = list(qs.order_by('-updated_at', '-id')[offset:offset + page_size])
        items = [serialize_order(o, stock_code=o.stock.code) for o in rows]
        return Response(_page_envelope(items, total, page, page_size))

    def post(self, request, cid):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        code = (request.data.get('code') or '').strip()
        side = (request.data.get('side') or '').strip().upper()
        if side not in ('BUY', 'SELL'):
            return _error('side 必须是 BUY 或 SELL')
        stock = Stock.objects.filter(code=code).first()
        if stock is None:
            return _error('股票不存在', 404)

        try:
            price = _parse_decimal(request.data.get('price'), 'price', min_value=DECIMAL_MIN)
            quantity = _parse_decimal(request.data.get('quantity'), 'quantity', min_value=DECIMAL_MIN)
            explicit_id = request.data.get('fundsAccountId')
            if explicit_id is not None and explicit_id != '':
                explicit_id = int(explicit_id)
            else:
                explicit_id = None
            account = _resolve_order_account(request.user, cid, stock, explicit_id)
        except StockError as exc:
            return _error(str(exc), exc.code)
        except (TypeError, ValueError):
            return _error('fundsAccountId 不是合法整数')

        # 下单 = 操作：COMPANY 账户要求「可操作」本公司（仅所辖管理员/超管；参赛代表只读）
        if not account_owned_by_user(
            account, request.user, _stock_operable_company_ids(request.user, cid),
        ):
            return _error('无权操作该资金账户', 403)

        try:
            order = _create_order(request.user, cid, stock, account, side, price, quantity)
        except StockError as exc:
            return _error(str(exc), exc.code)
        audit_services.log_action(
            'STOCK_ORDER_CREATE', actor=request.user, target=str(order.id),
            payload={'code': code, 'side': side, 'price': str(price), 'quantity': str(quantity)},
        )
        return Response(
            serialize_order(order, stock_code=stock.code), status=status.HTTP_201_CREATED,
        )


def _create_order(user, cid, stock, account, side, price, quantity):
    """下单事务：价格限 ±10%，锁账户行防超买超卖，
    未成交挂单合计占用（买占现金、卖占持仓）。
    """
    from .engine import comp_atomic, load_stock_config

    config = load_stock_config(cid)
    limit_raw = config.get('limitPct')
    limit_pct = Decimal(str(limit_raw if limit_raw is not None else 0.1))
    upper_raw = config.get('upperLimitPct')
    lower_raw = config.get('lowerLimitPct')
    upper_pct = Decimal(str(upper_raw if upper_raw is not None else limit_pct))
    lower_pct = Decimal(str(lower_raw if lower_raw is not None else limit_pct))
    upper_limit = (stock.current_price * (1 + upper_pct)).quantize(Decimal('0.01'))
    lower_limit = (stock.current_price * (1 - lower_pct)).quantize(Decimal('0.01'))
    if price > upper_limit + Decimal('0.001'):
        raise StockError(
            f'委托价不能超过 ￥{upper_limit}（当前价 ￥{stock.current_price} 的'
            f' +{int(upper_pct * 100)}%）')
    if price < lower_limit - Decimal('0.001'):
        raise StockError(
            f'委托价不能低于 ￥{lower_limit}（当前价 ￥{stock.current_price} 的'
            f' -{int(lower_pct * 100)}%）')

    with comp_atomic():
        locked_account = StockFundsAccount.objects.select_for_update().get(pk=account.id)

        available_balance = locked_account.cash_balance
        if locked_account.bind_field_id and locked_account.company_id:
            v = resolve_field_value_or_default(
                locked_account.company_id, locked_account.bind_field_id,
            )
            if v is not None:
                available_balance = v

        pending = StockOrder.objects.filter(
            funds_account_id=locked_account.id, stock_id=stock.id, status='PENDING',
        )
        pending_buy_cost = Decimal('0')
        pending_sell_shares = Decimal('0')
        for o in pending:
            if o.side == 'BUY':
                pending_buy_cost += Decimal(str(o.price)) * Decimal(str(o.quantity))
            else:
                pending_sell_shares += Decimal(str(o.quantity))

        if side == 'BUY':
            need = price * quantity
            if Decimal(str(available_balance)) < need + pending_buy_cost - Decimal('0.000001'):
                raise StockError('现金余额不足')
        else:
            holding = StockHolding.objects.filter(
                funds_account_id=locked_account.id, stock_id=stock.id,
            ).first()
            available_shares = Decimal(str(holding.shares if holding else 0)) - pending_sell_shares
            if available_shares < quantity - Decimal('0.000001'):
                raise StockError('持仓不足')

        return StockOrder.objects.create(
            stock_id=stock.id,
            funds_account_id=locked_account.id,
            side=side,
            price=price,
            quantity=quantity,
            amount=round2(price * quantity),
            status='PENDING',
            round=stock.round,
        )


class OrderItemView(APIView):
    """DELETE /stock/orders/{id} —— 撤单（仅 PENDING 且本人/所辖公司）。"""

    permission_classes = [IsAuthenticated]

    def delete(self, request, cid, pk):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        from .engine import comp_atomic

        with comp_atomic():
            # 与撮合引擎互斥：撮合在轮次推进事务内按内存快照落账并覆盖订单状态，
            # 撤单必须先拿到同一把 advisory 锁，否则推进期间提交的撤单会被引擎按旧单成交覆盖
            from .engine import _try_acquire_advance_xact_lock

            if not _try_acquire_advance_xact_lock(cid):
                return _error('轮次推进正在进行中，请稍候', 409)
            # select_for_update 锁订单行，防止撤单与撮合引擎并发竞态
            order = StockOrder.objects.select_for_update().filter(pk=pk).first()
            if order is None:
                return _error('订单不存在', 404)
            account = StockFundsAccount.objects.filter(pk=order.funds_account_id).first()
            if account is None:
                return _error('资金账户不存在', 404)
            if not account_owned_by_user(
                account, request.user, _stock_operable_company_ids(request.user, cid),
            ):
                return _error('无权操作该资金账户', 403)
            if order.status != 'PENDING':
                return _error('仅可撤销挂单')
            order.status = 'CANCELLED'
            order.save(update_fields=['status'])
        audit_services.log_action(
            'STOCK_ORDER_CANCEL', actor=request.user, target=str(order.id),
        )
        return Response({'id': order.id, 'status': order.status})


class AutoAdvanceView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _error('仅超级管理员可操作', 403)
        plan = scheduling.StockAdvanceSchedule.objects.filter(competition_id=cid).first()
        return Response(scheduling.schedule_data(plan))

    def post(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _error('仅超级管理员可操作', 403)
        enabled = request.data.get('enabled')
        if not isinstance(enabled, bool):
            return _error('请选择开启或停止自动推进')
        try:
            return Response(scheduling.configure(
                cid, request.user, enabled, request.data.get('intervalSeconds')))
        except StockError as exc:
            return _error(str(exc), exc.status_code)


class AdvanceRoundView(APIView):
    """POST /stock/round/advance —— 推进轮次（超级管理员）：单事务撮合+定价+K线+做市商，
    成功后由 engine 广播 stock-updated 信号。
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _error('仅超级管理员可操作', 403)
        data = request.data or {}
        stock_ids = data.get('stockIds')
        if stock_ids is not None:
            try:
                stock_ids = [int(x) for x in stock_ids]
            except (TypeError, ValueError):
                return _error('stockIds 不是合法整数列表')
        expected_round = data.get('expectedRound')
        if expected_round is not None:
            try:
                expected_round = int(expected_round)
            except (TypeError, ValueError):
                return _error('expectedRound 不是合法整数')
        try:
            result = scheduling.manual_advance(
                competition_id=cid,
                stock_ids=stock_ids,
                market_maker=data.get('marketMaker'),
                stock_config=data.get('stockConfig'),
                operator=request.user,
                expected_round=expected_round,
            )
        except StockError as exc:
            return _error(str(exc), exc.code)
        # 审计已在 engine.advance_round 内以 operator=request.user 记录（STOCK_ADVANCE_ROUND）
        return Response(result)


class SyncView(APIView):
    """GET /stock/sync —— 快照 + 增量同步（核心性能项）。

    since 空 → snapshot（全量薄字段，仍按 limit 分页）；带 since → delta（keyset，limit 截断置 hasMore）。
    续拉游标用上一响应的 cursor（v2 复合 token，按各集合 (updated_at, id) keyset 推进；
    serverTime 保留给展示与旧版 ISO 客户端）；orders/holdings/accounts 只返回我的。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        payload = build_sync_payload(
            user=request.user,
            since_raw=request.query_params.get('since'),
            limit_raw=request.query_params.get('limit'),
            competition_id=cid,
        )
        return Response(payload)


# 管理端（超级管理员）：新增股票/资金账户；行情/交易页只读。


_STOCK_DECIMAL_FIELDS = {
    'totalShares': 'total_shares', 'initNetProfit': 'init_net_profit',
    'initPrice': 'init_price', 'currentPrice': 'current_price',
}
_STOCK_FLOAT_FIELDS = {
    'industryPe': 'industry_pe', 'currentCarbon': 'current_carbon',
    'industryAvgCarbon': 'industry_avg_carbon', 'happiness': 'happiness',
}
_STOCK_TEXT_FIELDS = {
    'carbonFieldRef': 'carbon_field_ref', 'happinessFieldRef': 'happiness_field_ref',
    'industryAvgCarbonRefs': 'industry_avg_carbon_refs',
}


def _parse_pe_field_refs(raw) -> list[dict]:
    """校验并规范化 peFieldRefs：[{companyId, fieldId}]（去重、限 100 项）。"""
    if raw in (None, ''):
        return []
    if not isinstance(raw, list):
        raise StockError('peFieldRefs 必须是数组')
    result: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise StockError('peFieldRefs 的每一项必须是 {companyId, fieldId}')
        try:
            company_id = int(item.get('companyId'))
            field_id = int(item.get('fieldId'))
        except (TypeError, ValueError):
            raise StockError('peFieldRefs 的 companyId/fieldId 必须是整数') from None
        if (company_id, field_id) in seen:
            continue
        seen.add((company_id, field_id))
        result.append({'companyId': company_id, 'fieldId': field_id})
    if len(result) > 100:
        raise StockError('peFieldRefs 最多 100 项')
    return result


def _apply_stock_fields(stock, data: dict, *, creating: bool):
    """把管理端入参写入 Stock（Decimal 精度口径；缺省 currentPrice=initPrice）。"""
    if creating or 'code' in data:
        code = str(data.get('code') or '').strip()
        if not code:
            raise StockError('缺少参数 code')
        stock.code = code
    if creating or 'name' in data:
        name = str(data.get('name') or '').strip()
        if not name:
            raise StockError('缺少参数 name')
        stock.name = name
    for api_key, model_field in _STOCK_DECIMAL_FIELDS.items():
        if api_key in data and data.get(api_key) not in (None, ''):
            setattr(stock, model_field, _parse_decimal(data.get(api_key), api_key))
    if creating and stock.current_price is None:
        stock.current_price = stock.init_price  # 未给现价时以发行价起步
    for api_key, model_field in _STOCK_FLOAT_FIELDS.items():
        if api_key in data and data.get(api_key) not in (None, ''):
            try:
                setattr(stock, model_field, float(data.get(api_key)))
            except (TypeError, ValueError):
                raise StockError(f'{api_key} 不是合法数值') from None
    for api_key, model_field in _STOCK_TEXT_FIELDS.items():
        if api_key in data:
            setattr(stock, model_field, str(data.get(api_key) or ''))
    if 'peFieldRefs' in data:
        refs = _parse_pe_field_refs(data.get('peFieldRefs'))
        stock.pe_field_refs = refs
        pe = effective_pe(stock)
        stock.industry_pe = pe if pe is not None else random_pe()
    if creating:
        stock.industry_pe = stock.industry_pe or random_pe()
        stock.current_carbon = stock.current_carbon or 0.0
        stock.industry_avg_carbon = stock.industry_avg_carbon or 0.0
        stock.happiness = stock.happiness or 0.0


def _serialize_stock_admin(stock) -> dict:
    return {
        'id': stock.id, 'code': stock.code, 'name': stock.name,
        'totalShares': stock.total_shares, 'initNetProfit': stock.init_net_profit,
        'industryPe': stock.industry_pe, 'currentCarbon': stock.current_carbon,
        'industryAvgCarbon': stock.industry_avg_carbon, 'happiness': stock.happiness,
        'initPrice': stock.init_price, 'currentPrice': stock.current_price,
        'round': stock.round,
        'peFieldRefs': stock.pe_field_refs or [],
        'carbonFieldRef': stock.carbon_field_ref,
        'happinessFieldRef': stock.happiness_field_ref,
        'industryAvgCarbonRefs': stock.industry_avg_carbon_refs,
    }


def _serialize_account_admin(account) -> dict:
    return {
        'id': account.id, 'name': account.name, 'ownerType': account.owner_type,
        'companyId': account.company_id, 'userId': account.user_id,
        'cashBalance': account.cash_balance, 'bindFieldId': account.bind_field_id,
    }


def _validate_company_bind_field(company_id, bind_field_id, *, exclude_account_id=None):
    """公司账户的绑定字段必须是该公司所属产业的字段；返回错误消息或 None。"""
    if not bind_field_id:
        return None
    from apps.competition.companies.models import Company
    from apps.competition.industries.models import IndustryField

    company = Company.objects.filter(pk=company_id).first()
    if company is None:
        return '归属公司不存在'
    if not company.industry_key:
        return '归属公司尚未分配产业，不能绑定产业字段'
    field = IndustryField.objects.filter(pk=bind_field_id).first()
    if field is None:
        return '绑定字段不存在'
    from apps.competition.industries.services import field_available_to_industry

    if not field_available_to_industry(field, company.industry_key):
        return '绑定字段必须属于该公司对应的产业'
    if field.field_type != IndustryField.FieldType.NUMBER:
        return '绑定字段必须是数值字段'
    if field.is_calculated or (field.formula or '').strip():
        return '绑定字段不能是公式/计算字段（会被公式重算覆盖）'
    # 同一公司只允许一个账户绑定同一字段：撮合按账户独立结算后回写字段，
    # 多账户绑定会互相覆盖现金、凭空放大可交易资金
    others = StockFundsAccount.objects.filter(
        owner_type='COMPANY', company_id=company_id, bind_field_id=bind_field_id)
    if exclude_account_id:
        others = others.exclude(pk=exclude_account_id)
    if others.exists():
        return '该公司已有资金账户绑定该字段（多账户绑定会互相覆盖现金）'
    return None


class AccountListCreateView(APIView):
    """GET/POST /stock/accounts —— 资金账户管理（超级管理员）：新增资金账户。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        accounts = StockFundsAccount.objects.all().order_by('id')
        return Response({'items': [_serialize_account_admin(a) for a in accounts],
                         'total': accounts.count()})

    def post(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        name = str(request.data.get('name') or '').strip()
        if not name:
            return _error('缺少参数 name')
        owner_type = request.data.get('ownerType') or 'USER'
        if owner_type not in ('USER', 'COMPANY'):
            return _error('ownerType 应为 USER 或 COMPANY')
        if owner_type == 'USER' and not request.data.get('userId'):
            return _error('USER 账户缺少 userId')
        if owner_type == 'COMPANY' and not request.data.get('companyId'):
            return _error('COMPANY 账户缺少 companyId')
        if StockFundsAccount.objects.filter(name=name).exists():
            return _error(f'账户名 {name} 已存在')
        bind_field_id = (
            (request.data.get('bindFieldId') or None) if owner_type == 'COMPANY' else None
        )
        if bind_field_id:
            bind_error = _validate_company_bind_field(
                request.data.get('companyId'), bind_field_id)
            if bind_error:
                return _error(bind_error)
        account = StockFundsAccount(
            name=name, owner_type=owner_type,
            user_id=request.data.get('userId') or None,
            company_id=request.data.get('companyId') or None,
            # 个人账户不绑定产业字段（绑定字段只在公司账户下有意义）
            bind_field_id=bind_field_id,
        )
        # 公司账户的可用资金来自所绑定的产业字段，不走手工金额
        if owner_type == 'USER' and request.data.get('cashBalance') not in (None, ''):
            account.cash_balance = _parse_decimal(request.data.get('cashBalance'),
                                                  'cashBalance')
        account.save()
        return Response(_serialize_account_admin(account), status=status.HTTP_201_CREATED)


class AccountItemView(APIView):
    """PATCH/DELETE /stock/accounts/{id} —— 资金账户维护（超级管理员）。"""

    permission_classes = [IsAuthenticated]

    def patch(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        account = StockFundsAccount.objects.filter(pk=pk).first()
        if account is None:
            return _error('账户不存在', 404)
        if 'name' in request.data:
            name = str(request.data.get('name') or '').strip()
            if not name:
                return _error('账户名必填')
            if StockFundsAccount.objects.filter(name=name).exclude(pk=pk).exists():
                return _error(f'账户名 {name} 已存在')
            account.name = name
        if 'ownerType' in request.data:
            owner_type = request.data.get('ownerType')
            if owner_type not in ('USER', 'COMPANY'):
                return _error('ownerType 应为 USER 或 COMPANY')
            account.owner_type = owner_type
        for key, field in (('userId', 'user_id'), ('companyId', 'company_id'),
                           ('bindFieldId', 'bind_field_id')):
            if key in request.data:
                setattr(account, field, request.data.get(key) or None)
        if account.owner_type == 'USER' and request.data.get('cashBalance') not in (None, ''):
            account.cash_balance = _parse_decimal(request.data.get('cashBalance'),
                                                  'cashBalance')
        if account.owner_type == 'USER':
            account.bind_field_id = None
        elif account.bind_field_id:
            bind_error = _validate_company_bind_field(
                account.company_id, account.bind_field_id, exclude_account_id=account.id)
            if bind_error:
                return _error(bind_error)
        account.save()
        return Response(_serialize_account_admin(account))

    def delete(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        account = StockFundsAccount.objects.filter(pk=pk).first()
        if account is None:
            return _error('账户不存在', 404)
        if StockOrder.objects.filter(funds_account=account).exists():
            return _error('该账户存在委托单，不能删除')
        if StockHolding.objects.filter(funds_account=account).exists():
            return _error('该账户存在持仓，不能删除')
        account.delete()
        return Response({'ok': True})
