"""
Request and response bodies.

The JSON property names are the ones the connexion version exposed and the
portal frontend's generated client (frontend/src/rest/accounts-api) expects:
camelCase aliases on the wire, snake_case attributes in Python. Endpoints
serialize with by_alias=True and exclude_none=True, so unset properties are
left out rather than sent as null. The portal spreads the response over the
user it decoded from the JWT, and a null would overwrite those values.

These are plain pydantic models rather than ninja.Schema: Schema reads its
input through attribute access (made for Django model instances), so it would
take any JSON value, a list for instance, as an object with every field unset.
"""
from datetime import date
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class User(BaseModel):
    """Keycloak user"""

    # Accept both the JSON names and the Python names. Properties the schema
    # does not know (the portal sends its whole user object back) are ignored.
    model_config = ConfigDict(populate_by_name=True)

    id: Optional[str] = Field(None, description="user id")
    username: Optional[str] = Field(None, description="Username of the keycloak user")
    email: Optional[str] = Field(None, description="Email address of the keycloak user")
    first_name: Optional[str] = Field(None, alias="firstName", description="First Name of the keycloak user")
    last_name: Optional[str] = Field(None, alias="lastName", description="Last Name of the keycloak user")
    profiles: Optional[Dict[str, Any]] = Field(
        None, description="External links to user profiles (e.g. GitHub, Twitter, etc.)"
    )
    registration_date: Optional[date] = Field(None, alias="registrationDate")
    avatar: Optional[str] = None
    website: Optional[str] = None
    orcid: Optional[str] = None


class GetUsers200Response(BaseModel):
    users: List[User]


class UpdatePassword(BaseModel):
    old_password: str
    new_password: str


class Error(BaseModel):
    description: str
