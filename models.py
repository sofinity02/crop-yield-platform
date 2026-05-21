#модели таблиц

from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from geoalchemy2 import Geometry
from database import Base
import json

class User(Base):
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    username = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    is_active = Column(Boolean, default=True)
    
    # Связи
    fields = relationship("Field", back_populates="owner", cascade="all, delete-orphan")


class Field(Base):
    __tablename__ = "fields"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    geometry = Column(Geometry('POLYGON', srid=4326), nullable=False)  # GeoJSON
    area_km2 = Column(Float)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Внешний ключ
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    # Связи
    owner = relationship("User", back_populates="fields")
    simulations = relationship("Simulation", back_populates="field", cascade="all, delete-orphan")


class Simulation(Base):
    __tablename__ = "simulations"
    
    id = Column(Integer, primary_key=True, index=True)
    
    # Параметры симуляции
    crop_type = Column(String, nullable=False)
    soil_type = Column(String, nullable=False)
    irrigation_method = Column(Integer, nullable=False)
    start_date = Column(String, nullable=False)
    end_date = Column(String, nullable=False)
    
    # Результаты
    avg_dry_yield = Column(Float)
    avg_fresh_yield = Column(Float)
    total_cells = Column(Integer)
    successful_cells = Column(Integer)
    failed_cells = Column(Integer)
    
    # Детальные результаты (JSON)
    cells_data = Column(Text)  # JSON с результатами по каждой ячейке
    
    # Метаданные
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    processing_time_seconds = Column(Float)
    
    # Внешний ключ
    field_id = Column(Integer, ForeignKey("fields.id"), nullable=False)
    
    # Связи
    field = relationship("Field", back_populates="simulations")