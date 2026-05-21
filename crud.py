#операции с БД

from sqlalchemy.orm import Session
from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry import shape as shapely_shape
import models, schemas, auth
import json

# ========== USER ==========

def create_user(db: Session, user: schemas.UserCreate):
    hashed_password = auth.get_password_hash(user.password)
    db_user = models.User(
        email=user.email,
        username=user.username,
        hashed_password=hashed_password
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user

def get_user_by_username(db: Session, username: str):
    return db.query(models.User).filter(models.User.username == username).first()

# ========== FIELD ==========

def create_field(db: Session, field: schemas.FieldCreate, user_id: int):
    # Преобразуем GeoJSON в WKT для PostGIS
    geom = shapely_shape(field.geojson['geometry'])
    area_km2 = round(geom.area * 12100, 2)
    
    db_field = models.Field(
        name=field.name,
        geometry=from_shape(geom, srid=4326),
        area_km2=area_km2,
        owner_id=user_id
    )
    db.add(db_field)
    db.commit()
    db.refresh(db_field)
    return db_field

def get_user_fields(db: Session, user_id: int):
    fields = db.query(models.Field).filter(models.Field.owner_id == user_id).all()
    
    # Добавляем количество симуляций
    result = []
    for field in fields:
        result.append({
            "id": field.id,
            "name": field.name,
            "area_km2": field.area_km2,
            "created_at": field.created_at,
            "simulations_count": len(field.simulations)
        })
    return result

def get_field_by_id(db: Session, field_id: int, user_id: int):
    field = db.query(models.Field).filter(
        models.Field.id == field_id,
        models.Field.owner_id == user_id
    ).first()
    
    if field:
        # Преобразуем geometry обратно в GeoJSON
        geom = to_shape(field.geometry)
        return {
            "id": field.id,
            "name": field.name,
            "area_km2": field.area_km2,
            "created_at": field.created_at,
            "geometry": geom.__geo_interface__
        }
    return None

# ========== SIMULATION ==========

def create_simulation(db: Session, field_id: int, result_data: dict):
    db_simulation = models.Simulation(
        field_id=field_id,
        crop_type=result_data['simulation']['crop_type'],
        soil_type=result_data['simulation']['soil_type'],
        irrigation_method=result_data['simulation'].get('irrigation_method', 0),
        start_date=result_data['simulation']['period'].split(' → ')[0],
        end_date=result_data['simulation']['period'].split(' → ')[1],
        avg_dry_yield=result_data['average_yield']['dry_yield_t_ha'],
        avg_fresh_yield=result_data['average_yield']['fresh_yield_t_ha'],
        total_cells=result_data['simulation']['total_cells'],
        successful_cells=result_data['simulation']['successful_cells'],
        failed_cells=result_data['simulation']['failed_cells'],
        cells_data=json.dumps(result_data['cells'])
    )
    db.add(db_simulation)
    db.commit()
    db.refresh(db_simulation)
    return db_simulation

def get_field_simulations(db: Session, field_id: int, user_id: int):
    # Проверяем права доступа
    field = db.query(models.Field).filter(
        models.Field.id == field_id,
        models.Field.owner_id == user_id
    ).first()
    
    if not field:
        return None
    
    return field.simulations

def get_simulation_by_id(db: Session, simulation_id: int, user_id: int):
    simulation = db.query(models.Simulation).join(models.Field).filter(
        models.Simulation.id == simulation_id,
        models.Field.owner_id == user_id
    ).first()
    
    if simulation:
        return {
            "id": simulation.id,
            "field_id": simulation.field_id,
            "crop_type": simulation.crop_type,
            "soil_type": simulation.soil_type,
            "irrigation_method": simulation.irrigation_method,
            "start_date": simulation.start_date,
            "end_date": simulation.end_date,
            "avg_dry_yield": simulation.avg_dry_yield,
            "avg_fresh_yield": simulation.avg_fresh_yield,
            "total_cells": simulation.total_cells,
            "successful_cells": simulation.successful_cells,
            "failed_cells": simulation.failed_cells,
            "cells_data": json.loads(simulation.cells_data),
            "created_at": simulation.created_at
        }
    return None