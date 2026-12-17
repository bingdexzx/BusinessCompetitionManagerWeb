from django.urls import path

from apps.global_.firms.views import FirmDetailView, FirmListCreateView

urlpatterns = [
    path('firms', FirmListCreateView.as_view()),
    path('firms/<int:pk>', FirmDetailView.as_view()),
]
