import procrastinate

from src.shared.config import settings

queue_app = procrastinate.App(
    connector=procrastinate.PsycopgConnector(
        conninfo=settings.database_url.set(drivername="postgresql").render_as_string(
            hide_password=False
        ),
    ),
    import_paths=[
        "src.recording.task",
        "src.recording.purge",
        "src.health.model.task",
    ],
)
