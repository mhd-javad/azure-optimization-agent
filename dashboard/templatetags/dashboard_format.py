from datetime import date

from django import template
from django.utils.numberformat import format as number_format

register = template.Library()


@register.filter
def inr(value):
    amount = number_format(
        f"{value:.2f}", ".", 2, grouping=(3, 2, 0), thousand_sep=",", force_grouping=True
    )
    return f"₹{amount}"


@register.filter
def display_date(value):
    return date.fromisoformat(value).strftime("%d-%m-%Y")
