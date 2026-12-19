from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from app.db.models import CertificateItem, ItemStatus, Job, JobStatus
from app.services import certificate_service as worker

URL = "/api/v1/certificates/generate"
BODY = {"course_name": "Demo", "issue_date": "2026-12-19", "recipients": [{"name": "A"}, {"name": "B"}]}


def test_overlapping_submissions(client, db_session):
    headers = {"Idempotency-Key": str(uuid4())}
    with ThreadPoolExecutor(max_workers=5) as pool:
        replies = list(pool.map(lambda _: client.post(URL, json=BODY, headers=headers), range(5)))
    assert all(r.status_code == 202 for r in replies)
    assert len({r.json()["job_id"] for r in replies}) == 1
    assert db_session.query(Job).count() == 1
    assert db_session.query(CertificateItem).count() == 2
    assert db_session.query(Job).one().success_count == 2


def test_changed_payload_conflicts(client):
    headers = {"Idempotency-Key": str(uuid4())}
    assert client.post(URL, json=BODY, headers=headers).status_code == 202
    assert client.post(URL, json=dict(BODY, course_name="Other"), headers=headers).status_code == 409


def test_no_key_preserves_independent_jobs(client):
    assert client.post(URL, json=BODY).json()["job_id"] != client.post(URL, json=BODY).json()["job_id"]


def test_restart_with_one_interrupted_render(client, db_session, monkeypatch):
    job_id = client.post(URL, json=BODY).json()["job_id"]
    job = db_session.get(Job, job_id)
    ids = {item.certificate_id for item in job.items}
    job.status, job.success_count, job.completed_at = JobStatus.PROCESSING, 1, None
    item = next(i for i in job.items if i.recipient_name == "B")
    item.status, item.file_path = ItemStatus.PROCESSING, None
    db_session.commit()
    calls = []
    render = worker.generate_certificate_pdf

    def track(**kwargs):
        calls.append(kwargs["recipient_name"])
        return render(**kwargs)

    monkeypatch.setattr(worker, "generate_certificate_pdf", track)
    worker.recover_jobs()
    worker.recover_jobs()
    assert calls == ["B"]
    db_session.refresh(job)
    assert job.success_count == 2 and job.status == JobStatus.COMPLETED
    assert {item.certificate_id for item in job.items} == ids
