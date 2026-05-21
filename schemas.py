#Pydantic схемы

from pydantic import BaseModel, EmailStr
from typing import Optional, List
from datetime import datetime

# ========== USER ==========

class UserCreate(BaseModel):
    email: EmailStr
    username: str
    password: str

class UserLogin(BaseModel):
    username: str
    password: str

class UserResponse(BaseModel):
    id: int
    email: str
    username: str
    created_at: datetime
    
    class Config:
        from_attributes = True

class Token(BaseModel):
    access_token: str
    token_type: str

# ========== FIELD ==========

class FieldCreate(BaseModel):
    name: str
    geojson: dict

class FieldResponse(BaseModel):
    id: int
    name: str
    area_km2: Optional[float]
    created_at: datetime
    simulations_count: int = 0
    
    class Config:
        from_attributes = True

# ========== SIMULATION ==========

class SimulationCreate(BaseModel):
    field_id: int
    crop_type: str
    soil_type: str
    irrigation_method: int
    start_date: str
    end_date: str

class SimulationResponse(BaseModel):
    id: int
    crop_type: str
    soil_type: str
    irrigation_method: int
    start_date: str
    end_date: str
    avg_dry_yield: Optional[float]
    avg_fresh_yield: Optional[float]
    total_cells: int
    successful_cells: int
    created_at: datetime
    
    class Config:
        from_attributes = True