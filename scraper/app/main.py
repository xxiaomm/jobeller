import argparse
import sys
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from jobeller_boards import BoardManifestError

from app.companies import Board, get_configured_boards
from app.config import API_KEY, API_URL
from app.sources import greenhouse, lever
from app.stats import CompanyScrapeStats, ScrapeRunStats, print_recent_stats, save_run_stats

SCHEDULE_INTERVAL_SECONDS = 60 * 60
SOURCES = {"greenhouse": greenhouse, "lever": lever}


def run(
    board_token: str, company_name: str, *, source: str = "greenhouse", allow_empty_snapshot: bool = False,
) -> dict[str, int]:
    adapter = SOURCES[source]
    snapshot_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "source": source, "source_scope": board_token, "company": company_name,
        "snapshot_at": snapshot_at, "fetch_id": str(uuid4()),
        "jobs": [], "snapshot_complete": False, "raw_count": 0,
        "http_status": 0, "response_hash": None,
        "allow_empty_snapshot": allow_empty_snapshot,
    }
    raw_jobs = None
    try:
        raw_jobs = adapter.fetch_board_jobs(board_token)
        payload.update(raw_count=raw_jobs.raw_count, http_status=raw_jobs.http_status,
                       response_hash=raw_jobs.response_hash)
        jobs = [adapter.to_job_payload(raw_job, company_name, board_token) for raw_job in raw_jobs]
        if not jobs and not allow_empty_snapshot:
            raise ValueError(
                "Empty snapshot blocked; existing jobs are unchanged. "
                "After confirming the board has no jobs, rerun this company with --allow-empty-snapshot."
            )
        payload.update(jobs=jobs, snapshot_complete=True)
    except Exception as exc:
        # Failure evidence resets any pending confirmation without applying job data.
        evidence = raw_jobs if raw_jobs is not None else exc
        payload.update(
            raw_count=getattr(evidence, "raw_count", 0),
            http_status=getattr(evidence, "http_status", 0),
            response_hash=getattr(evidence, "response_hash", None),
            scrape_error=str(exc)[:1000],
        )
        try:
            report = httpx.post(f"{API_URL}/api/jobs/sync", json=payload,
                                headers={"Authorization": f"Bearer {API_KEY}"}, timeout=30)
            report.raise_for_status()
        except Exception as report_error:
            print(f"Could not report failed snapshot: {report_error}", file=sys.stderr)
        raise

    response = httpx.post(
        f"{API_URL}/api/jobs/sync",
        json=payload,
        headers={"Authorization": f"Bearer {API_KEY}"},
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if result.get("status") != "applied":
        raise ValueError(
            f"Snapshot {result.get('snapshot_id')} {result.get('status')}: {result.get('reason')}"
        )

    print(
        f"{company_name}: fetched {len(jobs)} jobs from {source} "
        f"({result['created']} created, {result['updated']} updated, "
        f"{result.get('deactivated', 0)} deactivated)"
    )
    return {
        "fetched": len(jobs),
        "created": result["created"],
        "updated": result["updated"],
        "deactivated": result.get("deactivated", 0),
    }


def run_companies(
    boards: Sequence[Board], *, allow_empty_snapshot: bool = False,
) -> ScrapeRunStats:
    if allow_empty_snapshot and len(boards) != 1:
        raise ValueError("Empty snapshots can only be allowed for a single company")
    started_at = datetime.now(timezone.utc)
    run_started = time.perf_counter()
    company_results: list[CompanyScrapeStats] = []

    for board in boards:
        company_started = time.perf_counter()
        try:
            counts = run(board.token, board.company, source=board.source, allow_empty_snapshot=allow_empty_snapshot)
            company_results.append(
                CompanyScrapeStats(
                    company=board.company,
                    source=board.source,
                    source_scope=board.token,
                    success=True,
                    duration_seconds=round(time.perf_counter() - company_started, 2),
                    **counts,
                )
            )
        except Exception as exc:
            company_results.append(
                CompanyScrapeStats(
                    company=board.company,
                    source=board.source,
                    source_scope=board.token,
                    success=False,
                    duration_seconds=round(time.perf_counter() - company_started, 2),
                    error=str(exc),
                )
            )
            print(f"{board.company} ({board.source}): scrape failed: {exc}", file=sys.stderr)

    finished_at = datetime.now(timezone.utc)
    stats = ScrapeRunStats(
        started_at=started_at.isoformat(),
        finished_at=finished_at.isoformat(),
        duration_seconds=round(time.perf_counter() - run_started, 2),
        companies_total=len(company_results),
        companies_succeeded=sum(result.success for result in company_results),
        companies_failed=sum(not result.success for result in company_results),
        fetched=sum(result.fetched for result in company_results),
        created=sum(result.created for result in company_results),
        updated=sum(result.updated for result in company_results),
        deactivated=sum(result.deactivated for result in company_results),
        companies=company_results,
    )
    history_path = save_run_stats(stats)
    print(
        f"Run summary: {stats.companies_succeeded}/{stats.companies_total} companies succeeded, "
        f"{stats.companies_failed} failed in {stats.duration_seconds:.2f}s; "
        f"fetched {stats.fetched}, created {stats.created}, updated {stats.updated}, "
        f"deactivated {stats.deactivated}"
    )
    print(f"Stats saved to {history_path}")
    return stats


def run_all(boards: Sequence[Board]) -> ScrapeRunStats:
    return run_companies([board for board in boards if board.enabled])


def run_on_schedule(boards: Sequence[Board]) -> None:
    """Run all configured sources immediately and then once every hour."""
    print("Starting hourly scraper schedule (interval: 1 hour)")
    while True:
        try:
            run_all(boards)
        except Exception as exc:
            # A temporary source/API failure should not stop future scheduled runs.
            print(f"Scheduled scrape failed: {exc}", file=sys.stderr)

        print("Next scheduled scrape in 1 hour")
        time.sleep(SCHEDULE_INTERVAL_SECONDS)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync complete public job board snapshots")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--schedule", action="store_true")
    modes.add_argument("--all", action="store_true")
    modes.add_argument("--stats", action="store_true")
    parser.add_argument("board_token", nargs="?")
    parser.add_argument("company_name", nargs="?")
    parser.add_argument("--source", choices=SOURCES, help="Job board source for a single board (default: greenhouse)")
    parser.add_argument(
        "--allow-empty-snapshot", action="store_true",
        help="Allow zero jobs to deactivate this board's jobs; single-company runs only",
    )
    args = parser.parse_args()
    bulk_mode = args.schedule or args.all or args.stats
    if bulk_mode and (args.board_token or args.company_name or args.source or args.allow_empty_snapshot):
        parser.error("bulk/stats modes cannot take company arguments, --source, or --allow-empty-snapshot")
    if not bulk_mode and (not args.board_token or not args.company_name):
        parser.error("provide both board_token and company_name")

    try:
        boards = get_configured_boards()
    except BoardManifestError as exc:
        parser.exit(1, f"Cannot start scraper: {exc}\n")

    if args.schedule:
        try:
            run_on_schedule(boards)
        except KeyboardInterrupt:
            print("Stopping scraper schedule")
        return

    if args.all:
        run_all(boards)
        return

    if args.stats:
        print_recent_stats()
        return

    stats = run_companies(
        [Board(args.source or "greenhouse", args.board_token, args.company_name)],
        allow_empty_snapshot=args.allow_empty_snapshot,
    )
    if stats.companies_failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
