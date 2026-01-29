# app/models/user.py
from sqlalchemy import Column, Integer, String, BigInteger, DateTime
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from app.models.base import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    
    # --- Auth via Telegram ---
    telegram_id = Column(BigInteger, unique=True, index=True, nullable=True)
    
    # --- Auth via Web/App (Frontend) ---
    email = Column(String, unique=True, index=True, nullable=True)
    password = Column(String, nullable=True) # HASH (Bcrypt)
    
    # --- Profile Info ---
    username = Column(String, nullable=True)
    full_name = Column(String, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relasi
    transactions = relationship("Transaction", back_populates="user")