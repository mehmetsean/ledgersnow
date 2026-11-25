def aging_bucket(days_past_due: int | None) -> str | None:
    if days_past_due is None:
        return None
    if days_past_due < 0:
        return "NOT_DUE"
    if days_past_due <= 30:
        return "0_30"
    if days_past_due <= 60:
        return "31_60"
    if days_past_due <= 90:
        return "61_90"
    return "91_PLUS"
