"""Context-aware hybrid anomaly detection and DC-vs-AC root-cause engine.

Combines:
1. IQR-trimmed Ridge expected-DC baseline (trained strictly on Days 1-10)
2. Calibrated Ross NOCT thermal residual
3. 22-inverter peer_ratio (cloud-invariant spatial context)
4. 4D IsolationForest anomaly score
5. Fleet-wide cloud suppression + 3-tick persistence filter
6. DC vs. AC divergence root-cause attribution (PV_Strings vs Inverter_Core vs DC_Bus_MPPT)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_squared_error, r2_score
from sklearn.preprocessing import StandardScaler

from src.config import (
    DAYLIGHT_IRRAD_THRESHOLD,
    HEALTH_STATUS_COMM_DROPOUT,
    HEALTH_STATUS_CRITICAL,
    HEALTH_STATUS_DEGRADED,
    HEALTH_STATUS_HEALTHY,
    HEALTH_STATUS_SENSOR_FAULT,
    HEALTH_STATUS_WARNING,
    NOCT_DEFAULT_C,
    TRAIN_TICK_COUNT,
)
from src.sensor_guard import SENSOR_STATUS_OK
from src.twin_state import PlantTwinState

FEATURE_COLS_4D = [
    "dc_residual_norm",
    "thermal_residual_z",
    "peer_ratio_dev",
    "conv_eff_drop",
]


@dataclass(frozen=True)
class AnomalyEngineConfig:
    """Tunable physics and ML detection parameters."""

    persistence_ticks: int = 3
    iforest_estimators: int = 150
    iforest_contamination: float = 0.03
    random_state: int = 42
    daylight_irrad_min: float = DAYLIGHT_IRRAD_THRESHOLD
    expected_dc_min_w: float = 100.0
    peer_ratio_alert_low: float = 0.84
    dc_resid_alert_low: float = -0.20
    thermal_resid_alert_c: float = 8.0
    eff_drop_alert: float = 0.05
    iforest_alert_score: float = 0.65
    cloud_fleet_ratio_max: float = 0.78
    cloud_peer_iqr_max: float = 0.16
    cloud_irrad_drop_thresh: float = -0.15


@dataclass
class HybridAnomalyEngine:
    """Zero-leakage hybrid detector trained strictly on Days 1-10 clean daylight data."""

    config: AnomalyEngineConfig = field(default_factory=AnomalyEngineConfig)
    _ridge: Ridge | None = None
    _scaler: StandardScaler | None = None
    _iforest: IsolationForest | None = None
    _inverters: list[str] = field(default_factory=list)
    _noct_c: float = NOCT_DEFAULT_C
    _dc_scale_w: float = 1000.0
    _thermal_mean: float = 0.0
    _thermal_std: float = 4.0
    _baseline_eff: float = 0.975
    _iforest_df_p5: float = -0.05
    _iforest_df_p95: float = 0.18
    _persistence: dict[str, int] = field(default_factory=dict)
    _last_irrad_by_tick: float | None = None
    _is_fitted: bool = False
    cumulative_alerts: int = 0
    fit_metrics: dict[str, Any] = field(default_factory=dict)

    def reset_runtime_state(self) -> None:
        """Reset streaming persistence counters without clearing fitted Days 1-10 models."""
        self._persistence.clear()
        self._last_irrad_by_tick = None
        self.cumulative_alerts = 0

    def _build_ridge_design(self, df: pd.DataFrame) -> np.ndarray:
        irr = df["IRRADIATION_CLEAN"].to_numpy(dtype=float)
        amb = df["AMBIENT_TEMPERATURE_CLEAN"].to_numpy(dtype=float)
        mod = df["MODULE_TEMPERATURE_CLEAN"].to_numpy(dtype=float)
        base = np.column_stack([irr, amb, mod, irr * mod])
        inv_codes = df["SOURCE_KEY"].astype(str).to_numpy()
        onehot = np.zeros((len(df), len(self._inverters)), dtype=float)
        inv_to_col = {inv_id: idx for idx, inv_id in enumerate(self._inverters)}
        for row_idx, inv_id in enumerate(inv_codes):
            col_idx = inv_to_col.get(inv_id)
            if col_idx is not None:
                onehot[row_idx, col_idx] = 1.0
        return np.hstack([base, onehot])

    def _expected_temp_noct(self, df: pd.DataFrame) -> np.ndarray:
        amb = df["AMBIENT_TEMPERATURE_CLEAN"].to_numpy(dtype=float)
        irr = np.clip(df["IRRADIATION_CLEAN"].to_numpy(dtype=float), 0.0, 1.6)
        return amb + ((self._noct_c - 20.0) / 0.8) * irr

    def fit(self, train_clean_df: pd.DataFrame) -> HybridAnomalyEngine:
        """Fit baseline Ridge, Ross NOCT, and 4D IsolationForest strictly on Days 1-10."""
        if train_clean_df.empty:
            raise ValueError("train_clean_df is empty; cannot fit HybridAnomalyEngine.")

        if "tick_idx" in train_clean_df.columns:
            max_tick = int(train_clean_df["tick_idx"].max())
            if max_tick >= TRAIN_TICK_COUNT:
                raise ValueError(
                    f"Temporal leakage blocked: training data contains tick_idx={max_tick} "
                    f"(must be < {TRAIN_TICK_COUNT}, Days 1-10 strictly)."
                )

        cfg = self.config
        self._inverters = sorted(train_clean_df["SOURCE_KEY"].astype(str).unique().tolist())

        # Filter to clean daylight observations only.
        clean_mask = (
            (train_clean_df["IRRADIATION_CLEAN"] >= cfg.daylight_irrad_min)
            & train_clean_df["DC_POWER_CLEAN"].notna()
            & train_clean_df["AMBIENT_TEMPERATURE_CLEAN"].notna()
            & train_clean_df["MODULE_TEMPERATURE_CLEAN"].notna()
            & train_clean_df["INVERTER_MODULE_TEMP_CLEAN"].notna()
        )
        if "sensor_status" in train_clean_df.columns:
            clean_mask = clean_mask & (train_clean_df["sensor_status"] == SENSOR_STATUS_OK)
        tr = train_clean_df.loc[clean_mask].copy()
        if len(tr) < 50:
            raise ValueError(f"Insufficient clean daylight training rows ({len(tr)} < 50).")

        y = tr["DC_POWER_CLEAN"].to_numpy(dtype=float)
        X = self._build_ridge_design(tr)

        # Stage 1 Ridge fit + IQR residual trimming on Days 1-10.
        initial = Ridge(alpha=1.0).fit(X, y)
        resid_init = y - initial.predict(X)
        q1, q3 = np.percentile(resid_init, [25, 75])
        iqr = max(float(q3 - q1), 1.0)
        inlier = (resid_init >= q1 - 1.5 * iqr) & (resid_init <= q3 + 1.5 * iqr)
        if int(inlier.sum()) < 50:
            inlier = np.ones(len(tr), dtype=bool)

        tr_in = tr.loc[inlier].copy()
        X_in = X[inlier]
        y_in = y[inlier]
        self._ridge = Ridge(alpha=1.0).fit(X_in, y_in)
        y_pred_in = np.clip(self._ridge.predict(X_in), 0.0, None)

        self._dc_scale_w = max(float(np.percentile(y_in, 95)), 250.0)

        # Calibrate effective Ross NOCT from Days 1-10 clean high-irradiance ticks.
        hi_irr = tr_in["IRRADIATION_CLEAN"] >= 0.2
        if int(hi_irr.sum()) >= 20:
            delta_t = (
                tr_in.loc[hi_irr, "INVERTER_MODULE_TEMP_CLEAN"]
                - tr_in.loc[hi_irr, "AMBIENT_TEMPERATURE_CLEAN"]
            )
            slope = float(np.median(delta_t / tr_in.loc[hi_irr, "IRRADIATION_CLEAN"]))
            self._noct_c = float(np.clip(20.0 + 0.8 * slope, 38.0, 52.0))
        else:
            self._noct_c = NOCT_DEFAULT_C

        # Baseline conversion efficiency (median over meaningful load).
        eff_mask = tr_in["DC_POWER_CLEAN"] >= 50.0
        self._baseline_eff = (
            float(np.clip(np.median(tr_in.loc[eff_mask, "conv_eff_clean"]), 0.90, 0.995))
            if eff_mask.any()
            else 0.975
        )

        # Compute 4D feature vectors on clean Days 1-10 inliers.
        exp_t = self._expected_temp_noct(tr_in)
        t_res = tr_in["INVERTER_MODULE_TEMP_CLEAN"].to_numpy(dtype=float) - exp_t
        self._thermal_mean = float(np.median(t_res))
        self._thermal_std = max(float(np.std(t_res)), 2.5)

        feats = self._compute_4d_features(tr_in, y_pred_in, t_res)
        self._scaler = StandardScaler().fit(feats)
        X_4d = self._scaler.transform(feats)

        self._iforest = IsolationForest(
            n_estimators=cfg.iforest_estimators,
            contamination=cfg.iforest_contamination,
            random_state=cfg.random_state,
        ).fit(X_4d)
        raw_scores = self._iforest.decision_function(X_4d)
        # Higher normalized score == more anomalous.
        self._iforest_df_p5 = float(np.percentile(raw_scores, 2))
        self._iforest_df_p95 = float(np.percentile(raw_scores, 98))

        self._is_fitted = True
        self.reset_runtime_state()

        train_rmse = float(np.sqrt(mean_squared_error(y_in, y_pred_in)))
        train_r2 = float(r2_score(y_in, y_pred_in))
        self.fit_metrics = {
            "train_rows_raw": int(len(tr)),
            "train_rows_iqr_inliers": int(len(tr_in)),
            "iqr_trimmed_rows": int(len(tr) - len(tr_in)),
            "baseline_rmse_train": round(train_rmse, 2),
            "baseline_r2_train": round(train_r2, 4),
            "calibrated_noct_c": round(self._noct_c, 2),
            "baseline_eff": round(self._baseline_eff, 4),
            "dc_scale_w": round(self._dc_scale_w, 2),
            "thermal_std_c": round(self._thermal_std, 2),
        }
        return self

    def _ensure_fitted(self) -> None:
        if not self._is_fitted or self._ridge is None or self._scaler is None or self._iforest is None:
            raise RuntimeError("HybridAnomalyEngine must be fitted on Days 1-10 before scoring.")

    def _compute_4d_features(
        self,
        df: pd.DataFrame,
        expected_dc: np.ndarray,
        thermal_res: np.ndarray,
    ) -> np.ndarray:
        dc_clean = df["DC_POWER_CLEAN"].to_numpy(dtype=float)
        peer_ratio = df["peer_ratio_dc_clean"].to_numpy(dtype=float)
        eff_clean = df["conv_eff_clean"].to_numpy(dtype=float)

        dc_res_norm = (dc_clean - expected_dc) / self._dc_scale_w
        thermal_z = (thermal_res - self._thermal_mean) / self._thermal_std
        peer_dev = np.where(expected_dc >= self.config.expected_dc_min_w, peer_ratio - 1.0, 0.0)
        eff_drop = np.where(dc_clean >= 50.0, np.maximum(0.0, self._baseline_eff - eff_clean), 0.0)
        return np.column_stack([dc_res_norm, thermal_z, peer_dev, eff_drop])

    def _normalize_iforest(self, decision_vals: np.ndarray) -> np.ndarray:
        span = max(self._iforest_df_p95 - self._iforest_df_p5, 1e-4)
        # decision_function: higher = normal, lower = anomalous -> invert into [0, 1].
        norm = (self._iforest_df_p95 - decision_vals) / span
        return np.clip(norm, 0.0, 1.0)

    def _detect_cloud_event(
        self,
        out: pd.DataFrame,
        expected_dc: np.ndarray,
        thermal_res: np.ndarray,
        irrad: float,
    ) -> bool:
        """Detect fleet-wide cloud-pass dips & thermal-inertia lag across healthy peers."""
        cfg = self.config
        if irrad < cfg.daylight_irrad_min:
            self._last_irrad_by_tick = irrad
            return False

        d_irrad = (irrad - self._last_irrad_by_tick) if self._last_irrad_by_tick is not None else 0.0
        self._last_irrad_by_tick = irrad

        ok_mask = (out["sensor_status"] == SENSOR_STATUS_OK).to_numpy(dtype=bool)
        if not np.any(ok_mask):
            return False

        dc_ok = out["DC_POWER_CLEAN"].to_numpy(dtype=float)[ok_mask]
        exp_ok = expected_dc[ok_mask]
        peer_ok = out["peer_ratio_dc_clean"].to_numpy(dtype=float)[ok_mask]
        t_res_ok = thermal_res[ok_mask]

        q25, q75 = np.percentile(peer_ok, [25, 75])
        peer_iqr = float(q75 - q25)
        fleet_med_t_res = float(np.median(t_res_ok))
        # Uniform fleet-wide thermal lag when irradiance drops suddenly under a cloud deck.
        fleet_thermal_lag = (fleet_med_t_res >= 6.0) and (peer_iqr < cfg.cloud_peer_iqr_max)

        valid_exp = exp_ok >= cfg.expected_dc_min_w
        if not np.any(valid_exp):
            return bool((d_irrad <= cfg.cloud_irrad_drop_thresh) or fleet_thermal_lag)

        fleet_vs_exp = float(np.median(dc_ok[valid_exp] / np.maximum(exp_ok[valid_exp], 1.0)))
        uniform_dip = (fleet_vs_exp < cfg.cloud_fleet_ratio_max) and (peer_iqr < cfg.cloud_peer_iqr_max)
        sharp_irrad_drop = (d_irrad <= cfg.cloud_irrad_drop_thresh) and (peer_iqr < cfg.cloud_peer_iqr_max)
        return bool(uniform_dip or sharp_irrad_drop or fleet_thermal_lag)

    def score_tick(self, clean_tick_df: pd.DataFrame) -> pd.DataFrame:
        """Score one Sensor-Guard-cleaned tick and update 3-tick persistence counters."""
        self._ensure_fitted()
        if clean_tick_df.empty:
            return clean_tick_df.copy()

        cfg = self.config
        out = clean_tick_df.copy()
        n = len(out)

        X_ridge = self._build_ridge_design(out)
        expected_dc = np.clip(self._ridge.predict(X_ridge), 0.0, None)  # type: ignore[union-attr]
        expected_temp = self._expected_temp_noct(out)
        thermal_res = out["INVERTER_MODULE_TEMP_CLEAN"].to_numpy(dtype=float) - expected_temp

        feats = self._compute_4d_features(out, expected_dc, thermal_res)
        X_4d = self._scaler.transform(feats)  # type: ignore[union-attr]
        iforest_raw = self._iforest.decision_function(X_4d)  # type: ignore[union-attr]
        iforest_score = self._normalize_iforest(iforest_raw)

        irrad = float(out["IRRADIATION_CLEAN"].iloc[0])
        is_daylight = irrad >= cfg.daylight_irrad_min
        is_cloud = self._detect_cloud_event(out, expected_dc, thermal_res, irrad)
        inv_temps = out["INVERTER_MODULE_TEMP_CLEAN"].to_numpy(dtype=float)
        fleet_med_temp = float(np.median(inv_temps)) if len(inv_temps) else 0.0
        temp_peer_diff = inv_temps - fleet_med_temp

        raw_flags: list[bool] = []
        alerts: list[bool] = []
        persist_counts: list[int] = []
        root_causes: list[str] = []
        evidences: list[str] = []
        severity_scores: list[float] = []

        for idx, row in enumerate(out.itertuples(index=False)):
            inv_id = str(row.SOURCE_KEY)
            s_status = str(row.sensor_status)
            dc_c = float(row.DC_POWER_CLEAN)
            eff_c = float(row.conv_eff_clean)
            peer_dc = float(row.peer_ratio_dc_clean)
            exp_dc_i = float(expected_dc[idx])
            dc_res_norm_i = float(feats[idx, 0])
            t_res_i = float(thermal_res[idx])
            eff_drop_i = float(feats[idx, 3])
            if_i = float(iforest_score[idx])

            if s_status != SENSOR_STATUS_OK or not is_daylight:
                # Corrupted sensors freeze decay & never fire equipment anomalies.
                if s_status != SENSOR_STATUS_OK:
                    self._persistence[inv_id] = 0
                raw_flags.append(False)
                alerts.append(False)
                persist_counts.append(self._persistence.get(inv_id, 0))
                root_causes.append("NONE")
                evidences.append(s_status if s_status != SENSOR_STATUS_OK else "NIGHT")
                severity_scores.append(0.0)
                continue

            # Explicit physical failure indicators (peer-relative thermal check prevents
            # fleet-wide cloud thermal-inertia false alarms while catching real overheats).
            t_peer_i = float(temp_peer_diff[idx])
            hard_outage = (exp_dc_i >= cfg.expected_dc_min_w) and (peer_dc < 0.15)
            thermal_fault = (t_res_i >= cfg.thermal_resid_alert_c) and (t_peer_i >= 4.0)
            eff_fault = (dc_c >= 50.0) and (eff_drop_i >= cfg.eff_drop_alert)
            peer_drop = (exp_dc_i >= cfg.expected_dc_min_w) and (peer_dc < cfg.peer_ratio_alert_low)
            dc_drop = (exp_dc_i >= cfg.expected_dc_min_w) and (dc_res_norm_i < cfg.dc_resid_alert_low)
            if_flag = if_i >= cfg.iforest_alert_score

            if is_cloud:
                # Suppress uniform fleet-wide cloud drops; still catch localized real faults!
                is_raw_anom = bool(hard_outage or thermal_fault or eff_fault or (peer_drop and not np.isclose(peer_dc, 1.0, atol=0.16)))
            else:
                is_raw_anom = bool(hard_outage or thermal_fault or eff_fault or peer_drop or (dc_drop and if_flag))

            if is_raw_anom:
                p_cnt = self._persistence.get(inv_id, 0) + 1
            else:
                p_cnt = 0
            self._persistence[inv_id] = p_cnt
            is_alert = p_cnt >= cfg.persistence_ticks

            # DC vs. AC divergence root-cause classification.
            cause = "NONE"
            ev_parts: list[str] = []
            if is_raw_anom:
                if hard_outage:
                    cause = "DC_Bus_MPPT"
                    ev_parts.append(f"hard_outage peer={peer_dc:.2f}")
                elif eff_fault or thermal_fault:
                    cause = "Inverter_Core"
                    if eff_fault:
                        ev_parts.append(f"conv_eff={eff_c:.3f} (drop {eff_drop_i:.3f})")
                    if thermal_fault:
                        ev_parts.append(f"thermal_resid=+{t_res_i:.1f}°C")
                elif peer_drop or dc_drop:
                    cause = "PV_Strings"
                    ev_parts.append(f"dc_peer={peer_dc:.2f}, dc_resid={dc_res_norm_i:.2f}")
                else:
                    cause = "PV_Strings"
                    ev_parts.append(f"iforest={if_i:.2f}")
                if is_alert:
                    self.cumulative_alerts += 1

            # Combined continuous severity in [0, 1] for health scoring & charts.
            sev = 0.0
            if is_raw_anom:
                sev = float(
                    np.clip(
                        max(
                            0.95 if hard_outage else 0.0,
                            abs(dc_res_norm_i) * 1.4 if (peer_drop or dc_drop) else 0.0,
                            (t_res_i / 20.0) if thermal_fault else 0.0,
                            (eff_drop_i / 0.15) if eff_fault else 0.0,
                            if_i * 0.7,
                        ),
                        0.15,
                        1.0,
                    )
                )

            raw_flags.append(is_raw_anom)
            alerts.append(is_alert)
            persist_counts.append(p_cnt)
            root_causes.append(cause if is_alert else "NONE")
            evidences.append("; ".join(ev_parts) if ev_parts else ("CLOUD_SUPPRESSED" if is_cloud else "OK"))
            severity_scores.append(round(sev, 4))

        out["expected_dc"] = np.round(expected_dc, 2)
        out["expected_temp_noct"] = np.round(expected_temp, 2)
        out["dc_residual"] = np.round(out["DC_POWER_CLEAN"].to_numpy(dtype=float) - expected_dc, 2)
        out["dc_residual_norm"] = np.round(feats[:, 0], 4)
        out["thermal_residual"] = np.round(thermal_res, 2)
        out["conv_eff_drop"] = np.round(feats[:, 3], 4)
        out["iforest_score"] = np.round(iforest_score, 4)
        out["is_cloud_event"] = bool(is_cloud)
        out["raw_anomaly"] = raw_flags
        out["persistence_count"] = persist_counts
        out["anomaly_alert"] = alerts
        out["root_cause"] = root_causes
        out["diagnostic_evidence"] = evidences
        out["anomaly_severity"] = severity_scores
        return out

    def score_dataframe(self, clean_df: pd.DataFrame, reset_state: bool = True) -> pd.DataFrame:
        """Score a multi-tick Sensor-Guard-cleaned DataFrame strictly tick-by-tick."""
        self._ensure_fitted()
        if reset_state:
            self.reset_runtime_state()
        if clean_df.empty:
            return clean_df.copy()
        ordered = clean_df.sort_values(["tick_idx", "SOURCE_KEY"], kind="mergesort")
        frames = [self.score_tick(grp) for _, grp in ordered.groupby("tick_idx", sort=True)]
        return pd.concat(frames, ignore_index=True)

    def apply_to_twin(self, twin_state: PlantTwinState, scored_tick_df: pd.DataFrame) -> None:
        """Propagate Sensor Guard, anomaly scores, and root-cause states onto PlantTwinState."""
        if scored_tick_df.empty:
            return
        ts = pd.Timestamp(scored_tick_df["DATE_TIME"].iloc[0])
        for row in scored_tick_df.itertuples(index=False):
            inv_id = str(row.SOURCE_KEY)
            if inv_id not in twin_state.inverters:
                continue
            inv = twin_state.inverters[inv_id]
            s_status = str(row.sensor_status)
            is_alert = bool(row.anomaly_alert)
            cause = str(row.root_cause)
            sev = float(row.anomaly_severity)
            ev = str(row.diagnostic_evidence)
            frozen = bool(row.rul_frozen)

            inv.rul_frozen = frozen
            if s_status == HEALTH_STATUS_COMM_DROPOUT:
                inv.overall_status = HEALTH_STATUS_COMM_DROPOUT
                inv.root_cause = "NONE"
                inv.sync_graph()
                continue
            if s_status == HEALTH_STATUS_SENSOR_FAULT:
                inv.overall_status = HEALTH_STATUS_SENSOR_FAULT
                inv.root_cause = "NONE"
                inv.sync_graph()
                continue

            # Clear prior sensor/comm flags when telemetry is valid again.
            if inv.overall_status in (HEALTH_STATUS_SENSOR_FAULT, HEALTH_STATUS_COMM_DROPOUT):
                inv.overall_status = HEALTH_STATUS_HEALTHY

            # Gentle exponential decay on active faults, gentle recovery when healthy.
            decay_rate = 2.8 if is_alert else 0.0
            recovery_rate = 0.25
            for sub_name, sub in inv.subsystems.items():
                if is_alert and (
                    cause == sub_name
                    or (cause == "Inverter_Core" and sub_name == "Cooling_Thermal" and float(row.thermal_residual) >= self.config.thermal_resid_alert_c)
                ):
                    new_score = sub.health_score - decay_rate * max(sev, 0.35)
                    sub.apply_update(
                        health_score=new_score,
                        anomaly_score=sev,
                        evidence=ev,
                        timestamp=ts,
                    )
                else:
                    new_score = min(100.0, sub.health_score + recovery_rate)
                    sub.apply_update(
                        health_score=new_score,
                        anomaly_score=float(row.iforest_score) if not is_alert else sub.anomaly_score * 0.85,
                        evidence="OK" if not is_alert else sub.evidence,
                        timestamp=ts,
                    )

            inv.root_cause = cause if is_alert else "NONE"
            inv.recompute_health_index()
            if is_alert and inv.overall_status == HEALTH_STATUS_HEALTHY:
                inv.overall_status = HEALTH_STATUS_WARNING
            elif is_alert and sev >= 0.85 and inv.health_index < 80.0:
                inv.overall_status = HEALTH_STATUS_CRITICAL if inv.health_index < 65.0 else HEALTH_STATUS_DEGRADED
            inv.sync_graph()
