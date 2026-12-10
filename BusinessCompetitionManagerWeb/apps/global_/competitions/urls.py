from django.urls import path

from apps.global_.competitions import permissions_view, views

urlpatterns = [
    path('competitions', views.CompetitionListCreateView.as_view()),
    path('competitions/<int:cid>', views.CompetitionDetailView.as_view()),
    path('competitions/<int:cid>/meta', views.CompetitionMetaView.as_view()),
    path('competitions/<int:cid>/transition', views.CompetitionTransitionView.as_view()),
    path('competitions/<int:cid>/rollback', views.CompetitionRollbackView.as_view()),
    path('competitions/<int:cid>/cancel', views.CompetitionCancelView.as_view()),
    path('competitions/<int:cid>/status-events', views.CompetitionStatusEventsView.as_view()),
    # 仪表盘布局（比赛包 dashboard.json）
    path('competitions/<int:cid>/dashboard', views.DashboardLayoutView.as_view()),
    path('competitions/<int:cid>/permissions',
         permissions_view.CompetitionPermissionView.as_view()),
]
