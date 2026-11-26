import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.agent.graph import shutdown_graph
from app.bot.engine import start_bot_background, stop_bot_background
from app.config import settings
from app.db.session import init_db
from app.services.scheduler import start_scheduler, stop_scheduler
from app.web.routes import router as web_router

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("substiq")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Initializing database...")
    await init_db()

    logger.info("Starting background APScheduler...")
    start_scheduler()

    logger.info("Starting Telegram bot background task...")
    await start_bot_background()

    logger.info("SubstiqAI system initialized successfully.")
    try:
        yield
    finally:
        logger.info("SubstiqAI shutting down gracefully...")
        stop_scheduler()
        await stop_bot_background()
        await shutdown_graph()
        logger.info("SubstiqAI shutdown complete.")


app = FastAPI(
    title="SubstiqAI Coordinator",
    description="Agentic Period-Reminder and Substitute-Teacher Coordination System",
    version="0.1.0",
    lifespan=lifespan,
)

# Include web interface routes
app.include_router(web_router)


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "bot_username": settings.TELEGRAM_BOT_USERNAME,
        "model": settings.GEMINI_MODEL,
        "tz": settings.TZ,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
