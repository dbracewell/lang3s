import datetime
from collections.abc import Iterable
from itertools import batched

import requests
from tqdm import tqdm

from lang3s.core.schema import (
    File,
    Job,
    JobAnnotateRequest,
    JobCreateRequest,
    JobType,
)

REQUEST_TIMEOUT_SECONDS = 30
LIST_PAGE_SIZE = 100


class JobService:
    def __init__(self, api_host: str, api_key: str):
        self._base_url: str = f"{api_host.rstrip('/')}/job"
        self.api_key: str = api_key

    def list_jobs(self) -> list[Job]:
        """Return every job visible to this API key, following ``next_cursor`` across pages."""
        jobs: list[Job] = []
        cursor = 1
        while True:
            response = requests.get(
                self._base_url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                params={"cursor": cursor, "limit": LIST_PAGE_SIZE},
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            page = response.json()
            jobs.extend(Job.model_validate(item) for item in page["items"])
            next_cursor = page.get("next_cursor")
            if not isinstance(next_cursor, int) or next_cursor <= cursor:
                return jobs
            cursor = next_cursor

    def create(self, request: JobCreateRequest) -> Job:
        response = requests.post(
            self._base_url,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=REQUEST_TIMEOUT_SECONDS,
            json=request.model_dump(mode="json"),
        )
        response.raise_for_status()
        try:
            return Job.model_validate(response.json())
        except Exception:
            print(
                f"Error validating response "
                f"(status={response.status_code}, url={response.url}, "
                f"content-type={response.headers.get('content-type')!r}): {response.text!r}"
            )
            raise

    def delete(self, job_id: int) -> Job:
        response = requests.delete(
            f"{self._base_url}/id/{job_id}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return Job.model_validate(response.json())

    def get(self, job_id: int) -> Job:
        response = requests.get(
            f"{self._base_url}/id/{job_id}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return Job.model_validate(response.json())

    def annotate(self, files: Iterable[File]) -> Job:
        job = self.create(
            JobCreateRequest(
                type_=JobType.Annotation,
                name=f"Annotation {datetime.datetime.now().isoformat()}",
            )
        )
        for batch in tqdm(batched(files, 100)):
            response = requests.post(
                f"{self._base_url}/annotate",
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=REQUEST_TIMEOUT_SECONDS,
                json=JobAnnotateRequest(
                    id=job.id,
                    files=list(batch),
                ).model_dump(mode="json"),
            )
            response.raise_for_status()
        response = requests.post(
            f"{self._base_url}/annotate",
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=REQUEST_TIMEOUT_SECONDS,
            json=JobAnnotateRequest(
                id=job.id,
                files=[],
                complete=True,
            ).model_dump(mode="json"),
        )
        response.raise_for_status()
        return self.get(job.id)
