import uvicorn
from app.config import Config

if __name__ == "__main__":
    print("Starting SentinelOps AI Multi-Agent Backend Server...")
    print(f"Serving on http://{Config.HOST}:{Config.PORT} (debug={Config.DEBUG})")
    uvicorn.run(
        "app.main:app",
        host=Config.HOST,
        port=Config.PORT,
        reload=Config.DEBUG,
    )
