from django.core.validators import MinValueValidator
from django.db import models


class ChatConversation(models.Model):
    session_key = models.CharField(max_length=40, db_index=True)
    title = models.CharField(max_length=60)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    def __str__(self):
        return self.title


class ChatMessage(models.Model):
    conversation = models.ForeignKey(ChatConversation, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=9, choices=[("user", "User"), ("assistant", "Assistant")])
    content = models.TextField()
    mode = models.CharField(max_length=7, choices=[("groq", "Groq"), ("offline", "Offline")])
    tools_used = models.JSONField(default=list, blank=True)
    token_count = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return f"{self.get_role_display()} — {self.content[:60]}"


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
