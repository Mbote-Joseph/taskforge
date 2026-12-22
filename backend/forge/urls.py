from django.urls import path

from workflow import views

urlpatterns = [
    path("api/workspace/", views.workspace),
    path("api/tasks/", views.tasks),
    path("api/tasks/<uuid:task_id>/", views.detail),
    path("api/tasks/<uuid:task_id>/retry/", views.retry),
    path("api/tasks/<uuid:task_id>/feedback/", views.feedback),
    path("api/tasks/<uuid:task_id>/download/<int:number>/<str:format>/", views.download),
]
