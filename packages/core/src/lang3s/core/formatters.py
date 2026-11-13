def format_seconds(total_seconds: float) -> str:
    sign = "-" if total_seconds < 0 else ""
    seconds_int = abs(int(total_seconds))

    minutes, seconds = divmod(seconds_int, 60)
    hours, minutes = divmod(minutes, 60)

    return f"{sign}{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_duration(start_time: float, end_time: float) -> str:
    return format_seconds(end_time - start_time)
