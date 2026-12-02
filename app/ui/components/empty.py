from __future__ import annotations

from app.ui.components.widgets import Card, EmptyState
from app.ui.state import AppState


def no_data_card(state: AppState) -> Card:
    card = Card(0)
    card.setMinimumHeight(380)
    card.lay.addWidget(EmptyState(
        "folder-open", "Nothing indexed yet",
        "Scan a folder and FileMind will categorize and analyse it. Everything stays on this computer.",
        "Scan a Folder", lambda: state.choose_and_scan(card)))
    return card
