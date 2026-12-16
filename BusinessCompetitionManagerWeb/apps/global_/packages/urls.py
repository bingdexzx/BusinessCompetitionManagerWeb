from django.urls import path

from apps.global_.packages import views

urlpatterns = [
    path('competitions/<int:cid>/package', views.PackageUploadView.as_view()),
    path('competitions/<int:cid>/package-requests', views.PackageChangeRequestListView.as_view()),
    path('competitions/<int:cid>/package-requests/force-unfreeze',
         views.PackageChangeForceUnfreezeView.as_view()),
    path('competitions/<int:cid>/package-requests/<int:pk>/approve',
         views.PackageChangeApproveView.as_view()),
    path('competitions/<int:cid>/package-requests/<int:pk>/reject',
         views.PackageChangeRejectView.as_view()),
    path('competitions/<int:cid>/packages', views.PackageListView.as_view()),
    path('competitions/<int:cid>/contract-types', views.ContractTypeListView.as_view()),
    path('competitions/<int:cid>/industries', views.IndustryListView.as_view()),
    path('plugins', views.PluginRegistryView.as_view()),
]
