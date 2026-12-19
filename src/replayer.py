"""Strict chronological replay engine enforcing Days 1-10 train / Days 11-34 live."""

from __future__ import annotations

from typing import Any

import pandas as pd

from src.config import FF_PRESETS_TICKS, LIVE_START_TICK, TICKS_PER_DAY, TRAIN_TICK_COUNT
from src.data_loader import PlantDataset
from src.twin_state import PlantTwinState


class ChronologicalReplayer:
    """Tick-by-tick chronological replayer with zero future lookahead and Time Machine jumps."""

    def __init__(
        self,
        dataset: PlantDataset,
        twin_state: PlantTwinState | None = None,
        start_at_live: bool = True,
    ) -> None:
        self.dataset = dataset
        self.twin_state = (
            twin_state
            if twin_state is not None
            else PlantTwinState(plant_id=dataset.plant_id, inverter_ids=dataset.inverters)
        )
        self._total_ticks = len(dataset.timestamps)
        self._live_start_tick = min(LIVE_START_TICK, max(self._total_ticks - 1, 0))
        self._current_tick = self._live_start_tick if start_at_live else 0
        self._is_playing = False

        # Pre-index frame slices by tick_idx for fast O(1) playback updates.
        self._ticks_map: dict[int, pd.DataFrame] = {
            int(t_idx): grp for t_idx, grp in dataset.df.groupby("tick_idx", sort=False)
        }
        self._sync_twin_to_current_tick()

    @property
    def current_tick(self) -> int:
        return self._current_tick

    @property
    def total_ticks(self) -> int:
        return self._total_ticks

    @property
    def live_start_tick(self) -> int:
        return self._live_start_tick

    @property
    def current_timestamp(self) -> pd.Timestamp:
        return self.dataset.timestamps[self._current_tick]

    @property
    def current_day(self) -> int:
        return (self._current_tick // TICKS_PER_DAY) + 1

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    @property
    def is_at_end(self) -> bool:
        return self._current_tick >= self._total_ticks - 1

    @property
    def progress_fraction(self) -> float:
        denom = max(self._total_ticks - 1 - self._live_start_tick, 1)
        return float(min(max((self._current_tick - self._live_start_tick) / denom, 0.0), 1.0))

    @property
    def time_machine_events(self) -> dict[str, dict[str, Any]]:
        return dict(self.dataset.time_machine_events)

    def get_train_df(self) -> pd.DataFrame:
        """Return strictly Days 1-10 training split (tick_idx < 960)."""
        return self.dataset.df.loc[self.dataset.df["tick_idx"] < TRAIN_TICK_COUNT].copy()

    def get_live_df(self) -> pd.DataFrame:
        """Return strictly Days 11-34 live evaluation split (tick_idx >= 960)."""
        return self.dataset.df.loc[self.dataset.df["tick_idx"] >= TRAIN_TICK_COUNT].copy()

    def play(self) -> None:
        self._is_playing = True

    def pause(self) -> None:
        self._is_playing = False

    def _sync_twin_to_current_tick(self) -> pd.DataFrame:
        frame = self._ticks_map.get(self._current_tick, pd.DataFrame())
        self.twin_state.update_from_tick(
            frame,
            timestamp=self.current_timestamp,
            tick_idx=self._current_tick,
        )
        return frame

    def step(self, n: int = 1) -> pd.DataFrame:
        """Advance replay by n ticks (clamped at dataset end) and update twin state."""
        if n < 1:
            return self.get_current_frame()
        target = min(self._current_tick + int(n), self._total_ticks - 1)
        frame = self.get_current_frame()
        while self._current_tick < target:
            self._current_tick += 1
            frame = self._sync_twin_to_current_tick()
        if self.is_at_end:
            self._is_playing = False
        return frame

    def advance_if_playing(self, n: int = 1) -> bool:
        """Hook for non-blocking Streamlit auto-playback fragments."""
        if not self._is_playing or self.is_at_end:
            self._is_playing = False
            return False
        self.step(n)
        return True

    def fast_forward(self, hours: int = 0, days: int = 0) -> pd.DataFrame:
        """Fast-forward by hours/days without peeking ahead past target tick."""
        ticks = int(hours) * 4 + int(days) * TICKS_PER_DAY
        return self.step(ticks)

    def fast_forward_preset(self, preset: str) -> pd.DataFrame:
        """Jump forward using a standard preset key ('+6h', '+1d', '+5d')."""
        if preset not in FF_PRESETS_TICKS:
            raise ValueError(f"Unknown preset '{preset}'. Expected one of {list(FF_PRESETS_TICKS)}.")
        return self.step(FF_PRESETS_TICKS[preset])

    def jump_to_tick(self, tick_idx: int) -> pd.DataFrame:
        """Jump directly to a specific tick index and sync twin state."""
        clamped = min(max(int(tick_idx), 0), self._total_ticks - 1)
        self._is_playing = False
        self._current_tick = clamped
        return self._sync_twin_to_current_tick()

    def jump_to_timestamp(self, ts: pd.Timestamp | str) -> pd.DataFrame:
        """Jump to the exact (or nearest earlier) timestamp on the master grid."""
        target = pd.Timestamp(ts)
        pos = int(self.dataset.timestamps.searchsorted(target, side="right")) - 1
        return self.jump_to_tick(max(pos, 0))

    def jump_to_event(self, event_key: str) -> dict[str, Any]:
        """Historical Time Machine jump to a named dataset event."""
        if event_key not in self.dataset.time_machine_events:
            raise KeyError(
                f"Unknown event_key='{event_key}'. Available: {list(self.dataset.time_machine_events)}"
            )
        event = self.dataset.time_machine_events[event_key]
        self.jump_to_tick(event["tick_idx"])
        return event

    def reset(self, to_live_start: bool = True) -> pd.DataFrame:
        """Pause playback, reset twin state, and return to live start (Day 11) or tick 0."""
        self._is_playing = False
        self.twin_state.reset()
        self._current_tick = self._live_start_tick if to_live_start else 0
        return self._sync_twin_to_current_tick()

    def get_current_frame(self) -> pd.DataFrame:
        """Return raw telemetry rows for ONLY the current tick."""
        return self._ticks_map.get(self._current_tick, pd.DataFrame()).copy()

    def get_history_df(
        self,
        inverter_id: str | None = None,
        window_ticks: int | None = None,
        include_train: bool = True,
    ) -> pd.DataFrame:
        """Return historical rows strictly <= current_tick (zero future lookahead)."""
        lo_tick = 0 if include_train else self._live_start_tick
        if window_ticks is not None:
            lo_tick = max(lo_tick, self._current_tick - int(window_ticks) + 1)
        df = self.dataset.df
        mask = (df["tick_idx"] >= lo_tick) & (df["tick_idx"] <= self._current_tick)
        if inverter_id is not None:
            mask = mask & (df["SOURCE_KEY"] == inverter_id)
        return df.loc[mask].copy()
