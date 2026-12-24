from fastapi import FastAPI

app = FastAPI(title="Онлайн-запись")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}