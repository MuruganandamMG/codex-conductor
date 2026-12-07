"""The shared paper-and-ink palette for the terminal workspace."""
from textual.theme import Theme


PAPER_THEME = Theme(
    name='conductor-paper',
    primary='#c35435', secondary='#335f93', accent='#c35435',
    foreground='#272b35', background='#f5f2eb', surface='#fffdf8', panel='#eeeae1',
    success='#c35435', warning='#9b641e', error='#b33e39',
    dark=False, text_alpha=1,
)
