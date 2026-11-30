"""Device status: telemetry stand-in. Simulated, and only seeded for the demo ticket's printer."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.db.models import DeviceStatusRow
from agent_suite.domain.models import DeviceStatus


def _status_from_row(row: DeviceStatusRow) -> DeviceStatus:
    return DeviceStatus(
        asset_id=row.asset_id,
        available=True,
        printer_detected=row.printer_detected,
        print_service_state=row.print_service_state,
        queued_jobs=row.queued_jobs,
        last_successful_print_at=row.last_successful_print_at.isoformat() if row.last_successful_print_at else "",
        observed_at=row.observed_at.isoformat(),
        simulated=row.simulated,
    )


async def _current_row(session: AsyncSession, asset_id: str, now: datetime) -> DeviceStatusRow | None:
    return await session.scalar(
        select(DeviceStatusRow)
        .where(
            DeviceStatusRow.asset_id == asset_id,
            DeviceStatusRow.valid_from <= now,
            DeviceStatusRow.valid_until > now,
        )
        .order_by(DeviceStatusRow.observed_at.desc())
        .limit(1)
    )


async def get_device_status(session: AsyncSession, asset_id: str, now: datetime, enabled: bool) -> DeviceStatus:
    if not enabled:
        return DeviceStatus(asset_id=asset_id, available=False, note="Device status is switched off for this run.")
    row = await _current_row(session, asset_id, now)
    if row is None:
        return DeviceStatus(asset_id=asset_id, available=False, note="No device reading is available for this asset.")
    return _status_from_row(row)


async def restart_print_service(
    session: AsyncSession, printer_asset_id: str, now: datetime
) -> tuple[DeviceStatus | None, DeviceStatus | None]:
    """Simulated restart. A seeded reading moves to running with an empty queue; without one nothing changes."""
    row = await _current_row(session, printer_asset_id, now)
    if row is None:
        return None, None
    before = _status_from_row(row)
    row.print_service_state = "running"
    row.queued_jobs = 0
    row.observed_at = now
    await session.flush()
    return before, _status_from_row(row)
