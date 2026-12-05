"""FastAPI dependencies shared by the endpoints: settings, database, case opener."""

from fastapi import Request

from portal_plane.api.db import Database
from portal_plane.api.services.case_opener_client import CaseOpener
from portal_plane.api.settings import PortalSettings

__all__ = ["get_case_opener", "get_database", "get_settings"]


def get_settings(request: Request) -> PortalSettings:
    settings = request.app.state.settings
    assert isinstance(settings, PortalSettings)
    return settings


def get_database(request: Request) -> Database:
    database = request.app.state.database
    assert isinstance(database, Database)
    return database


def get_case_opener(request: Request) -> CaseOpener:
    opener: CaseOpener = request.app.state.case_opener
    return opener
