"""Operator-only local CLI; requires database access, never a public-user privilege."""
import argparse
import asyncio
import json

from sqlalchemy import select

from app.db.session import async_session_factory
from app.models.job import JobSnapshot, JobSyncState
from app.services.job_sync import acquire_sync_lock, approve_snapshot, supersede_candidate


async def execute(args):
    async with async_session_factory() as db:
        if args.command == "list":
            snapshots = (await db.execute(select(JobSnapshot).where(
                JobSnapshot.status == "quarantined",
            ).order_by(JobSnapshot.received_at.desc()).limit(100))).scalars().all()
            for snapshot in snapshots:
                print(json.dumps({
                    "id": snapshot.id, "source": snapshot.source,
                    "source_scope": snapshot.source_scope, "snapshot_at": snapshot.snapshot_at.isoformat(),
                    "raw_count": snapshot.raw_count, "http_status": snapshot.http_status,
                    "response_hash": snapshot.response_hash, "reason": snapshot.reason,
                }))
        elif args.command == "approve":
            result = await approve_snapshot(args.snapshot_id, args.reason, db)
            print(result.model_dump_json())
        else:
            await acquire_sync_lock(db, args.source, args.scope)
            state = await db.get(JobSyncState, (args.source, args.scope))
            if state is None:
                state = JobSyncState(source=args.source, source_scope=args.scope)
                db.add(state)
            state.drop_threshold = args.threshold
            state.confirmation_interval_seconds = args.interval
            # A changed policy requires a fresh confirmation sequence.
            await supersede_candidate(state, db)
            await db.commit()
            print("Scope integrity policy updated")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List the latest 100 pending snapshots")
    approve = commands.add_parser("approve", help="Apply the current quarantined snapshot")
    approve.add_argument("snapshot_id")
    approve.add_argument("--reason", required=True)
    policy = commands.add_parser("set-policy", help="Configure one source scope")
    policy.add_argument("source")
    policy.add_argument("scope")
    policy.add_argument("--threshold", type=float, default=0.5)
    policy.add_argument("--interval", type=int, default=3600)
    args = parser.parse_args()
    if args.command == "set-policy" and (not 0 <= args.threshold < 1 or args.interval <= 0):
        parser.error("threshold must be in [0, 1) and interval must be positive")
    try:
        asyncio.run(execute(args))
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
