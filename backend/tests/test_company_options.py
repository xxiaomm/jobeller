from app.db.session import get_db
from app.main import app
from app.services.job_alerts import send_next_job_alert
from test_core_flows import SERVICE_HEADERS, create_user, job_payload
from test_job_alerts import configure_alert_mail, snapshot, submit  # noqa: F401


async def test_company_options_search_all_names_but_limit_default_choices(client):
    for index, company in enumerate(["Acme", "acme", "Acme Labs", "Other Acme", "Closed Co", "100% Labs", "100x Labs",
                                     *(f"Company {i}" for i in range(9))]):
        job = {**job_payload(f"option-{index}", company=company), "is_active": company != "Closed Co"}
        assert (await client.post("/api/jobs", json=job, headers=SERVICE_HEADERS)).status_code == 201
    path = "/api/companies/options"
    defaults = (await client.get(path)).json()
    assert len(defaults) == 8
    assert defaults[0] == {"name": "Acme", "open_jobs": 2}
    assert "Closed Co" not in {option["name"] for option in defaults}
    assert [option["name"] for option in (await client.get(path, params={"q": " ACME "})).json()] == [
        "Acme", "Acme Labs", "Other Acme",
    ]
    assert (await client.get(path, params={"q": "Closed Co"})).json() == [{"name": "Closed Co", "open_jobs": 0}]
    assert (await client.get(path, params={"q": "100%"})).json() == [{"name": "100% Labs", "open_jobs": 1}]


async def test_company_multiselect_combines_with_saved_search_filters(client, email_sender, configure_alert_mail):
    token = await create_user(client, email_sender)
    headers = {"Authorization": f"Bearer {token}"}
    saved = await client.post("/api/saved-searches", headers=headers, json={
        "name": "Selected companies", "filters": {"companies": ["Stripe", "Airbnb", "Stripe"], "title": "Python"},
    })
    assert saved.status_code == 201, saved.text
    assert saved.json()["filters"] == {"companies": ["Airbnb", "Stripe"], "title": "Python"}
    for company, scope in (("Airbnb", "airbnb"), ("Stripe", "stripe"), ("Stripe Labs", "stripe-labs")):
        initial = job_payload(f"{scope}-old", source_scope=scope, company=company)
        match = job_payload(f"{scope}-new", source_scope=scope, company=company, title="Python Engineer")
        await submit(client, {**snapshot(initial, minutes=-2), "source_scope": scope, "company": company})
        await submit(client, {**snapshot(initial, match), "source_scope": scope, "company": company})

    response = await client.get("/api/jobs", params=[
        ("companies", "stripe"), ("companies", "Airbnb"), ("title", "Python"),
    ])
    assert response.status_code == 200, response.text
    assert {job["company"] for job in response.json()["items"]} == {"Airbnb", "Stripe"}
    assert (await client.get("/api/jobs", params=[("companies", str(i)) for i in range(21)])).status_code == 422

    sent = []

    async def collect(message):
        sent.append(str(message["Subject"]))

    async for db in app.dependency_overrides[get_db]():
        assert await send_next_job_alert(db, collect)
        assert await send_next_job_alert(db, collect)
        assert not await send_next_job_alert(db, collect)
    assert {subject.rsplit(" at ", 1)[1] for subject in sent} == {"Airbnb", "Stripe"}
