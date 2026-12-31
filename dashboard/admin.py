from django.contrib import admin

from .models import ChatConversation, ChatMessage, RecommendationDecision


@admin.register(ChatConversation)
class ChatConversationAdmin(admin.ModelAdmin):
    list_display = ("title", "created_at", "updated_at")
    exclude = ("session_key",)


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ("conversation", "role", "mode", "token_count", "created_at")


@admin.register(RecommendationDecision)
class RecommendationDecisionAdmin(admin.ModelAdmin):
    list_display = ("resource", "decision", "estimated_saving_inr", "data_source", "created_at")
