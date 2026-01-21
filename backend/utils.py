import re

def natural_sort_key(s):
    """
    Returns a key for alphanumeric sorting that mimics Windows 11 default behavior.
    Example: 'video 2' comes before 'video 10'.
    """
    return [int(text) if text.isdigit() else text.lower()
            for text in re.split('([0-9]+)', str(s))]
