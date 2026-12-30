"""结算服务：结算只算分——各公司每财年财务报表字段 + 评分准则（聚合/方向/权重）min-max
归一求总分 → 名次（并列同名次、跳号），不自动评奖/写档案；奖项人工发放（个人奖记一人、
集体奖记队伍全员），落 AwardGrant + 按 grant_id 写全局 AwardRecord 以便精确回收。
"""

import logging
import math

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.industries.models import CompanyFieldValue
from apps.competition.settlement.models import (
    AwardDefinition, AwardGrant, AwardResult, ScoringCriterion, SettlementRun,
)

logger = logging.getLogger(__name__)

# 个人奖候选人单次返回上限（搜索框用，避免一次拉全量）
CANDIDATE_LIMIT = 300


class AwardError(Exception):
    """奖项发放/撤销的业务错误（视图映射为 400）。"""


class SettlementError(ValueError):
    """评分配置或数据不足，不能生成有效排名。"""


def _metric(values, aggregation):
    numbers = [float(v) for v in values if not isinstance(v, bool)]
    if not numbers or len(numbers) != len(values) or not all(map(math.isfinite, numbers)):
        raise ValueError
    if aggregation == ScoringCriterion.Aggregation.LATEST:
        return numbers[-1]
    total = math.fsum(numbers)
    return total / len(numbers) if aggregation == ScoringCriterion.Aggregation.AVERAGE else total


def _compute_settlement():
    criteria = list(ScoringCriterion.objects.filter(enabled=True))
    for c in criteria:
        if (not math.isfinite(c.weight) or c.weight < 0
                or c.direction not in ScoringCriterion.Direction.values
                or c.aggregation not in ScoringCriterion.Aggregation.values):
            raise SettlementError(f'请检查评分准则「{c.name}」的权重、方向与聚合方式')
    criteria = [c for c in criteria if c.weight > 0]
    if not criteria:
        raise SettlementError('请至少启用一项权重大于 0 的评分准则')
    companies = list(Company.objects.filter(status=Company.Status.ACTIVE).only('id', 'name'))
    if not companies:
        raise SettlementError('没有可参与结算的公司')

    # 财年序列优先，仅在完全没有财年行时读取实体值。
    rows = CompanyFieldValue.objects.filter(
        company_id__in=[co.id for co in companies], field_key__in=[c.field_key for c in criteria],
    ).order_by('fiscal_year__year').values_list('company_id', 'field_key', 'fiscal_year_id', 'value')
    annual, entity = {}, {}
    for cid, key, year, value in rows.iterator(chunk_size=2000):
        target = entity if year is None else annual
        target.setdefault((cid, key), []).append(value)
    raw, bounds = {}, {}
    for c in criteria:
        values = {}
        for co in companies:
            key = (co.id, c.field_key)
            series = annual.get(key, entity.get(key, []))
            try:
                values[co.id] = _metric(series, c.aggregation)
            except (TypeError, ValueError, OverflowError) as exc:
                raise SettlementError(
                    f'「{co.name}」的「{c.name}」（{c.field_key}）缺失或数值无效，请核对后重试') from exc
        raw[c.id] = values
        lo, hi = min(values.values()), max(values.values())
        if not math.isfinite(hi - lo):
            raise SettlementError(f'「{c.name}」的数值超出计算范围')
        bounds[c.id] = lo, hi

    scored = []
    for company in companies:
        total, detail = 0.0, {}
        for c in criteria:
            lo, hi = bounds[c.id]
            value = raw[c.id][company.id]
            norm = 0.5 if hi == lo else (value - lo) / (hi - lo)
            if c.direction == ScoringCriterion.Direction.LOWER_BETTER:
                norm = 1 - norm
            contrib = c.weight * norm * 100
            total += contrib
            if not math.isfinite(total):
                raise SettlementError('评分总分超出范围，请检查权重')
            detail[str(c.id)] = {
                'value': value, 'normalized': round(norm, 4),
                'weight': c.weight, 'score': round(contrib, 2),
            }
        scored.append({'company': company, 'score': round(total, 2), 'detail': detail})

    # 排名（并列同名次、跳号）
    scored.sort(key=lambda r: -r['score'])
    rank, prev_score = 0, None
    for i, row in enumerate(scored, start=1):
        if prev_score is None or row['score'] != prev_score:
            rank = i
            prev_score = row['score']
        row['rank'] = rank
    return criteria, scored


def _entries_payload(scored) -> list:
    return [
        {'companyId': r['company'].id, 'companyName': r['company'].name,
         'rank': r['rank'], 'score': r['score'], 'detail': r['detail']}
        for r in scored
    ]


def preview_settlement() -> dict:
    """试算：只算分排名、不写任何记录，供结算前预演。"""
    criteria, scored = _compute_settlement()
    return {
        'criteria': [
            {'id': c.id, 'detailKey': str(c.id), 'name': c.name, 'fieldKey': c.field_key,
             'aggregation': c.aggregation, 'direction': c.direction, 'weight': c.weight}
            for c in criteria
        ],
        'entries': _entries_payload(scored),
        'preview': True,
    }


def run_settlement(*, competition, user=None) -> SettlementRun:
    """执行结算（只计算得分与名次）；返回 SettlementRun。须在比赛上下文中。"""
    criteria, scored = _compute_settlement()

    alias = ctx.get_competition_alias() or 'default'
    with transaction.atomic(using=alias):
        run = SettlementRun.objects.create(
            status=SettlementRun.Status.SUCCESS,
            criteria_snapshot=[
                {'id': c.id, 'detailKey': str(c.id), 'name': c.name, 'fieldKey': c.field_key,
                 'aggregation': c.aggregation,
                 'direction': c.direction, 'weight': c.weight}
                for c in criteria
            ],
            result={'entries': _entries_payload(scored)},
            created_by=getattr(user, 'id', None),
            created_by_username=getattr(user, 'username', ''),
            finished_at=timezone.now(),
        )
        AwardResult.objects.bulk_create([
            AwardResult(
                settlement_run=run, company=r['company'], rank=r['rank'],
                score=r['score'], detail=r['detail'],
            )
            for r in scored
        ])
    return run


def company_recipient_ids(company: Company | None) -> list:
    """公司对应队伍的全员用户 ID（集体奖受益范围）：取 Company.team_id 全部成员。
    无队伍映射/无成员时返回空列表（发放会被拒绝，避免「发了但没人」）。
    """
    if company is None or not company.team_id:
        return []
    from apps.global_.teams.models import TeamMember

    return list(TeamMember.objects.filter(team_id=company.team_id).values_list('user_id', flat=True))


def list_candidates(competition_id: int, keyword: str = '') -> list:
    """个人奖候选人：本比赛全部成员（可按用户名/显示名搜索）+ 所属公司名。"""
    from apps.global_.memberships.models import CompetitionMembership
    from apps.global_.teams.models import TeamMember

    qs = (
        CompetitionMembership.objects
        .filter(competition_id=competition_id, is_active=True)
        .order_by('user__username')
    )
    keyword = (keyword or '').strip()
    if keyword:
        qs = qs.filter(
            Q(user__username__icontains=keyword) | Q(user__display_name__icontains=keyword))

    # 先筛选并截取候选人，跨库查询只涉及本页的队伍和公司。
    candidates = list(qs.values_list(
        'user_id', 'user__username', 'user__display_name')[:CANDIDATE_LIMIT])
    if not candidates:
        return []
    memberships = TeamMember.objects.filter(
        team__competition_id=competition_id, user_id__in=[row[0] for row in candidates],
        team__company_id__isnull=False,
    ).values_list('user_id', 'team__company_id')
    user_company = {}
    for uid, company_id in memberships:
        user_company.setdefault(uid, company_id)
    names = dict(Company.objects.filter(
        pk__in=set(user_company.values())).values_list('id', 'name'))

    return [{
        'userId': uid,
        'username': username,
        'displayName': display_name or username,
        'companyId': user_company.get(uid),
        'companyName': names.get(user_company.get(uid), ''),
    } for uid, username, display_name in candidates]


def _medal_for(award: AwardDefinition):
    if not award.medal_level:
        return None
    from apps.global_.profiles.models import MedalAsset

    medal = MedalAsset.objects.filter(award_level=award.medal_level).first()
    if medal is None:
        medal = MedalAsset.objects.create(
            award_level=award.medal_level,
            display_name=f'{award.medal_level}电子奖牌',
            display_asset=_default_medal_svg(award.medal_level),
        )
    return medal


def _profile_record(grant, award, competition, medal, user_id, company_name):
    from apps.global_.profiles.models import AwardRecord

    return AwardRecord(
        user_id=user_id, competition_id=competition.id, grant_id=grant.id,
        competition_name=competition.name, team_name=company_name,
        award_name=award.name, award_kind=award.kind, medal=medal,
        detail={'source': 'MANUAL', 'awardId': award.id, 'note': grant.note},
    )


def _write_profile_records(*, grant, award, competition, medal, recipients) -> int:
    from apps.global_.profiles.models import AwardRecord

    # 与 uniq_user_comp_grant 一致。只更新人工发奖字段，保留历史名次、分数及创建时间。
    records = [
        _profile_record(grant, award, competition, medal, user_id, company_name)
        for user_id, _user_name, company_name in recipients
    ]
    AwardRecord.objects.bulk_create(
        records, batch_size=500, update_conflicts=True,
        unique_fields=['user', 'competition_id', 'grant_id'],
        update_fields=['competition_name', 'team_name', 'award_name', 'award_kind', 'medal', 'detail'],
    )
    return len(records)


def grant_award(*, competition, award: AwardDefinition, granted_by=None,
                target_user=None, company: Company | None = None, note: str = '') -> AwardGrant:
    from django.contrib.auth import get_user_model

    note = (note or '').strip()
    if award.kind == AwardDefinition.Kind.INDIVIDUAL:
        if target_user is None:
            raise AwardError('个人奖必须指定获奖人')
        if company is not None:
            raise AwardError('个人奖不能指定公司')
        recipients = [(target_user.id, target_user.username, '')]
        grant_fields = {
            'kind': AwardGrant.Kind.INDIVIDUAL,
            'user_id': target_user.id,
            'user_name': target_user.username,
            'recipient_ids': [target_user.id],
            'recipient_count': 1,
        }
    else:
        if company is None:
            raise AwardError('集体奖必须指定公司')
        if target_user is not None:
            raise AwardError('集体奖不能指定个人')
        user_ids = company_recipient_ids(company)
        if not user_ids:
            raise AwardError(f'公司「{company.name}」没有对应队伍成员，无法发放集体奖')
        users = list(get_user_model().objects.filter(pk__in=user_ids).only('id', 'username'))
        recipients = [(u.id, u.username, company.name) for u in users]
        grant_fields = {
            'kind': AwardGrant.Kind.COLLECTIVE,
            'company': company,
            'recipient_ids': [u.id for u in users],
            'recipient_count': len(recipients),
        }

    medal = _medal_for(award)
    alias = ctx.get_competition_alias() or 'default'
    with transaction.atomic(using=alias):
        grant = AwardGrant.objects.create(
            award=award, note=note, **grant_fields,
            granted_by=getattr(granted_by, 'id', None),
            granted_by_username=getattr(granted_by, 'username', ''),
        )
    try:
        with transaction.atomic(using='default'):
            recipient_count = _write_profile_records(
                grant=grant, award=award, competition=competition,
                medal=medal, recipients=recipients)
    except Exception:
        # 全局档案写入失败：撤回刚创建的发放记录，避免“有发放无档案”。
        try:
            AwardGrant.objects.using(alias).filter(pk=grant.pk).delete()
        except Exception:
            logger.exception('回滚奖项发放记录失败 grant=%s', grant.pk)
        raise
    if grant.recipient_count != recipient_count:
        grant.recipient_count = recipient_count
        grant.save(update_fields=['recipient_count'])
    return grant


def _delete_profile_records(competition_id: int, grant_ids: list) -> int:
    from apps.global_.profiles.models import AwardRecord

    if not grant_ids:
        return 0
    deleted, _ = AwardRecord.objects.filter(
        competition_id=competition_id, grant_id__in=grant_ids).delete()
    return deleted


def revoke_grant(*, grant: AwardGrant, competition_id: int) -> int:
    """撤销一次发放：先回收档案记录，再删除发放记录。"""
    from apps.global_.profiles.models import AwardRecord

    grant_id = grant.pk
    records = list(AwardRecord.objects.filter(
        competition_id=competition_id, grant_id=grant_id))
    with transaction.atomic(using='default'):
        removed = _delete_profile_records(competition_id, [grant_id])
    alias = ctx.get_competition_alias() or 'default'
    try:
        with transaction.atomic(using=alias):
            grant.delete()
    except Exception:
        # 比赛库删除失败时尽力恢复刚删掉的档案，避免两库状态进一步分叉。
        try:
            from apps.global_.competitions.models import Competition

            live_grant = (AwardGrant.objects.using(alias)
                          .select_related('award').filter(pk=grant_id).first())
            if live_grant is not None:
                competition = Competition.objects.using('default').get(pk=competition_id)
                with transaction.atomic(using='default'):
                    _write_profile_records(
                        grant=live_grant, award=live_grant.award,
                        competition=competition, medal=_medal_for(live_grant.award),
                        recipients=[
                            (row.user_id, '', row.team_name) for row in records
                        ])
        except Exception:
            logger.exception('撤销奖项时恢复档案记录失败 grant=%s', grant_id)
        raise
    return removed


def revoke_award_definition(*, award: AwardDefinition, competition_id: int) -> int:
    """删除奖项定义前，先回收它所有已发放记录（避免档案里留下无主奖项）。"""
    from apps.global_.profiles.models import AwardRecord

    award_id = award.pk
    grant_ids = list(award.grants.values_list('id', flat=True))
    snapshots = {}
    records = AwardRecord.objects.filter(
        competition_id=competition_id, grant_id__in=grant_ids,
    ).values_list('grant_id', 'user_id', 'team_name')
    for grant_id, user_id, team_name in records:
        snapshots.setdefault(grant_id, []).append((user_id, '', team_name))
    with transaction.atomic(using='default'):
        removed = _delete_profile_records(competition_id, grant_ids)
    alias = ctx.get_competition_alias() or 'default'
    try:
        with transaction.atomic(using=alias):
            award.delete()
    except Exception:
        # 删除奖项定义失败时，若定义仍存在，尽力恢复档案记录。
        try:
            from apps.global_.competitions.models import Competition

            live_award = AwardDefinition.objects.using(alias).filter(pk=award_id).first()
            if live_award is not None:
                competition = Competition.objects.using('default').get(pk=competition_id)
                medal = _medal_for(live_award)
                for live_grant in AwardGrant.objects.using(alias).filter(pk__in=snapshots.keys()):
                    with transaction.atomic(using='default'):
                        _write_profile_records(
                            grant=live_grant, award=live_award,
                            competition=competition, medal=medal,
                            recipients=snapshots[live_grant.pk])
        except Exception:
            logger.exception('删除奖项定义时恢复档案记录失败 award=%s', award_id)
        raise
    return removed


def reconcile_award_records(competition_id: int, *, dry_run: bool = False) -> dict:
    """以比赛库 AwardGrant 为权威，补建缺失档案并清理无主/多出的档案记录。"""
    from apps.global_.competitions.models import Competition
    from apps.global_.profiles.models import AwardRecord

    competition = Competition.objects.using('default').filter(
        pk=competition_id).first()
    if competition is None:
        raise AwardError(f'比赛 {competition_id} 不存在')
    grants = list(
        AwardGrant.objects.select_related('award', 'company').order_by('id'))
    grant_ids = {grant.id for grant in grants}
    records = list(
        AwardRecord.objects.using('default')
        .filter(competition_id=competition_id, grant_id__isnull=False)
        .values('id', 'user_id', 'grant_id'))
    by_grant = {}
    for record in records:
        by_grant.setdefault(record['grant_id'], []).append(record)

    create_rows = []
    remove_ids = []
    for grant in grants:
        grant_records = by_grant.get(grant.id, [])
        expected_ids = []
        for raw in (grant.recipient_ids or []):
            try:
                expected_ids.append(int(raw))
            except (TypeError, ValueError):
                continue
        if not expected_ids:
            if grant.kind == AwardGrant.Kind.INDIVIDUAL and grant.user_id:
                expected_ids = [grant.user_id]
            elif grant_records:
                expected_ids = sorted({row['user_id'] for row in grant_records})
            elif grant.kind == AwardGrant.Kind.COLLECTIVE and grant.company_id:
                expected_ids = company_recipient_ids(grant.company)
        expected = set(expected_ids)
        existing = {row['user_id'] for row in grant_records}
        for row in grant_records:
            if row['user_id'] not in expected:
                remove_ids.append(row['id'])
        for user_id in expected:
            if user_id not in existing:
                create_rows.append((grant, user_id))
    for record in records:
        if record['grant_id'] not in grant_ids:
            remove_ids.append(record['id'])

    if dry_run:
        return {
            'created': len(create_rows), 'removed': len(remove_ids),
            'grants': len(grants),
        }
    with transaction.atomic(using='default'):
        if remove_ids:
            AwardRecord.objects.using('default').filter(
                id__in=remove_ids).delete()
        medals, missing = {}, []
        for grant, user_id in create_rows:
            award = grant.award
            if award.medal_level not in medals:
                medals[award.medal_level] = _medal_for(award)
            company_name = (grant.company.name if grant.kind == AwardGrant.Kind.COLLECTIVE
                            and grant.company is not None else '')
            missing.append(_profile_record(
                grant, award, competition, medals[award.medal_level], user_id, company_name))
        # 对账仅补缺，不能覆盖并发写入的档案。
        AwardRecord.objects.using('default').bulk_create(
            missing, batch_size=500, ignore_conflicts=True)
    return {
        'created': len(create_rows), 'removed': len(remove_ids),
        'grants': len(grants),
    }


_MEDAL_COLORS = {
    '一等奖': ('#f6c445', '#d99e2b'),
    '二等奖': ('#cfd6e4', '#9aa7bd'),
    '三等奖': ('#d9a066', '#b0763c'),
}


def _default_medal_svg(award_level: str) -> str:
    fill, stroke = _MEDAL_COLORS.get(award_level, ('#8ecae6', '#219ebc'))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">'
        f'<circle cx="60" cy="60" r="52" fill="{fill}" stroke="{stroke}" stroke-width="6"/>'
        f'<circle cx="60" cy="60" r="38" fill="none" stroke="{stroke}" stroke-width="2"/>'
        f'<text x="60" y="70" font-size="22" text-anchor="middle" fill="{stroke}">'
        f'{award_level}</text></svg>'
    )
