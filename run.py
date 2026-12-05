"""Single-command entrypoint to launch RoutineMatch AI locally."""

import uvicorn
from app.config import settings


def main() -> None:
    print(f"Starting RoutineMatch AI on http://{settings.host}:{settings.port}")
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
