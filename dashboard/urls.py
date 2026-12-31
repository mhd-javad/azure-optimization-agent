from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("chat/", views.chat, name="chat"),
    path("chat/history/", views.chat_history, name="chat_history"),
    path("chat/history/<int:pk>/", views.chat_detail, name="chat_detail"),
    path("chat/history/<int:pk>/delete/", views.chat_delete, name="chat_delete"),
    path("decide/", views.decide, name="decide"),
]
