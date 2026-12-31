from django import forms

from .models import RecommendationDecision


class RecommendationDecisionForm(forms.ModelForm):
    class Meta:
        model = RecommendationDecision
        fields = ("resource", "service", "decision", "estimated_saving_inr", "reason", "data_source")
