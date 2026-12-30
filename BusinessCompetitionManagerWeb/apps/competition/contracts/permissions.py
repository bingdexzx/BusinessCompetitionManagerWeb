"""合同代签仅按比赛管理员的明确辖区授权。"""

from apps.common.authority import user_membership
from apps.common.context import get_competition_id
from apps.global_.memberships.models import CompetitionMembership


def can_represent(user, company_id):
    if user.is_superuser:
        return True
    member = user_membership(user, get_competition_id())
    return bool(member and member.identity == CompetitionMembership.Identity.ADMIN
                and company_id in (member.managed_companies or []))


def signing_managers(company_id):
    members = CompetitionMembership.objects.filter(
        competition_id=get_competition_id(), is_active=True, identity=CompetitionMembership.Identity.ADMIN)
    return {member.user_id for member in members if company_id in (member.managed_companies or [])}
