from django.core.validators import MinValueValidator
from django.db import models


class RecommendationDecision(models.Model):
    class Decision(models.TextChoices):
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    resource = models.CharField(max_length=200)
    service = models.CharField(max_length=200)
    decision = models.CharField(max_length=8, choices=Decision.choices)
    estimated_saving_inr = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(0)]
    )
    reason = models.CharField(max_length=300)
    data_source = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.resource} — {self.get_decision_display()} ({self.data_source})"
