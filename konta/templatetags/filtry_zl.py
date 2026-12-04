from django import template

register = template.Library()


@register.filter
def zl(wartosc):
    """Kwota z przecinkiem i 2 miejscami po przecinku: Decimal('500.00') -> '500,00'."""
    if wartosc is None or wartosc == '':
        return '—'
    try:
        return f'{float(wartosc):.2f}'.replace('.', ',')
    except (TypeError, ValueError):
        return str(wartosc)