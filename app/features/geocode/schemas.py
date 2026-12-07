from pydantic import BaseModel


class GeocodeResultOut(BaseModel):
    label: str
    area: str
    public_address: str
    lat: float
    lng: float
