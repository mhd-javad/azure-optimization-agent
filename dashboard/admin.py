from django.contrib import admin

from .models import RecommendationDecision


@admin.register(RecommendationDecision)
class RecommendationDecisionAdmin(admin.ModelAdmin):
    list_display = ("resource", "decision", "estimated_saving_inr", "data_source", "created_at")
