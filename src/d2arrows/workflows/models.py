from pydantic import BaseModel

from d2arrows.workflows.workflows_client import WORKFLOWS_BASE_URL


class WorkflowInfo(BaseModel):
    name: str
    instrument_session: str  # also called namespace in workflows syntax
    uid: str

    @property
    def workflow_url(self) -> str:

        return f"{WORKFLOWS_BASE_URL}/workflows/{self.instrument_session}/{self.instrument_session}:{self.name}:{self.uid}"  # noqa


if __name__ == "__main__":
    workflow = WorkflowInfo(
        name="i15-1-eiger-self-correction-event-jr4tz",
        instrument_session="nr46030-1",
        uid="e87a7021-de71-4622-86e6-e0526c41adcf",
    )

    print(workflow.workflow_url)
