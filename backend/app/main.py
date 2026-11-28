"""
iEZ FastAPI Application
Main entry point for the backend API.
"""
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from contextlib import asynccontextmanager

from .config import settings
from .database import init_db
from .auth.router import router as auth_router
from .routers.validator import router as validator_router
from .routers.validation_profiles import router as validation_profiles_router
from .routers.iodb_compare import router as iodb_compare_router
from .routers.datasheet import router as datasheet_router
from .routers.coversheet import router as coversheet_router
from .routers.instrument_list import router as instrument_list_router
from .routers.io_list import router as io_list_router
from .routers.process_data import router as process_data_router
from .routers.process_db import router as process_db_router
from .routers.cable_schedule import router as cable_schedule_router
from .routers.drum_schedule import router as drum_schedule_router
from .routers.gland_quantity import router as gland_quantity_router
from .routers.lug_quantity import router as lug_quantity_router
from .routers.junction_box_schedule import router as junction_box_schedule_router
from .routers.cable_complete import router as cable_complete_router
from .routers.loop_wiring import router as loop_wiring_router
from .routers.sdie import router as sdie_router
from .routers.sop_datasheet import router as sop_datasheet_router
from .routers.lt_radar import router as lt_radar_router
from .routers.deploy import router as deploy_router
from .routers.tbe import router as tbe_router
from .routers.admin_users import router as admin_router
from .routers.approvals import router as approvals_router
from .routers.employees import router as employees_router
from .routers.notifications import router as notifications_router
from .routers.notification_routes import router as notification_routes_router
from .routers.idc import router as idc_router
from .routers.idc_ws import router as idc_ws_router
from .routers.projects import router as projects_router
from .routers.coversheet_mdl import router as coversheet_mdl_router
from .routers.coversheet_template import router as coversheet_template_router
from .routers.coversheet_builder import router as coversheet_builder_router
from .routers.loop_wiring_test import router as loop_wiring_test_router
from .routers.shared_iodb import router as shared_iodb_router
from .routers.loop_wiring_assignment import router as loop_wiring_assignment_router
from .routers.loop_wiring_engine import router as loop_wiring_engine_router
from .routers.deliverables import router as deliverables_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Handles startup and shutdown events.
    """
    # Startup: Initialize database
    print("🚀 Starting iEZ API...")
    init_db()
    print("✅ Database initialized")
    
    yield
    
    # Shutdown
    print("👋 Shutting down iEZ API...")


# Create FastAPI application
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Backend API for iEZ - Instrumentation Engineering EZ document generator",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    lifespan=lifespan
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response: Response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# Include routers
app.include_router(auth_router, prefix="/api")
app.include_router(validator_router, prefix="/api")
app.include_router(validation_profiles_router, prefix="/api")
app.include_router(iodb_compare_router, prefix="/api")
app.include_router(datasheet_router, prefix="/api")
app.include_router(coversheet_router, prefix="/api")
app.include_router(instrument_list_router, prefix="/api")
app.include_router(io_list_router, prefix="/api")
app.include_router(process_data_router, prefix="/api")
app.include_router(process_db_router, prefix="/api")
app.include_router(cable_schedule_router, prefix="/api")
app.include_router(drum_schedule_router, prefix="/api")
app.include_router(gland_quantity_router, prefix="/api")
app.include_router(lug_quantity_router, prefix="/api")
app.include_router(junction_box_schedule_router, prefix="/api")
app.include_router(cable_complete_router, prefix="/api")
app.include_router(loop_wiring_router, prefix="/api")
app.include_router(sdie_router, prefix="/api")
app.include_router(sop_datasheet_router, prefix="/api")
app.include_router(lt_radar_router, prefix="/api")
app.include_router(deploy_router, prefix="/api")
app.include_router(admin_router, prefix="/api")
app.include_router(approvals_router, prefix="/api")
app.include_router(employees_router, prefix="/api")
app.include_router(notifications_router, prefix="/api")
app.include_router(notification_routes_router, prefix="/api")
app.include_router(tbe_router, prefix="/api")
app.include_router(idc_router, prefix="/api")
app.include_router(idc_ws_router, prefix="/api")
app.include_router(projects_router, prefix="/api")
app.include_router(coversheet_mdl_router, prefix="/api")
app.include_router(coversheet_template_router, prefix="/api")
app.include_router(coversheet_builder_router, prefix="/api")
app.include_router(loop_wiring_test_router, prefix="/api")
app.include_router(shared_iodb_router, prefix="/api")
app.include_router(loop_wiring_assignment_router, prefix="/api")
app.include_router(loop_wiring_engine_router, prefix="/api")
app.include_router(deliverables_router, prefix="/api")


@app.get("/")
def root():
    """Root endpoint - API health check."""
    return {
        "name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "status": "running"
    }


@app.get("/health")
def health_check():
    """Health check endpoint for monitoring."""
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.DEBUG
    )
