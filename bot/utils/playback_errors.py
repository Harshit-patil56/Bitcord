"""Short, actionable playback failures suitable for Discord messages."""
import re


def playback_error_message(error: Exception) -> str:
    message = re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', str(error)).strip()
    lower = message.lower()
    if any(term in lower for term in ('confirm your age', 'age-restricted', 'age restricted')):
        return (
            'YouTube requires an eligible signed-in account for this age-restricted video. '
            'Ask the bot owner to configure or refresh YouTube cookies, or choose an unrestricted upload.'
        )
    if any(term in lower for term in ("sign in to confirm", 'login required', 'log in to', 'sign in to')):
        return (
            'YouTube requires authentication for this video or connection. '
            'The bot owner needs to configure or refresh YouTube cookies.'
        )
    return message[:1400] or 'Playback failed. Please try another track.'
