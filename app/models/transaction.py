# app/models/transaction.py
from sqlalchemy import Column, Integer, String, Date, Numeric, Boolean, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB 
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.models.base import Base

class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, index=True)
    
    # Relasi ke User
    user_id = Column(Integer, ForeignKey("users.id"))
    user = relationship("User", back_populates="transactions")

    # Info File
    image_path = Column(String, nullable=True)

    # Hasil Ekstraksi (Context Engineering Result)
    merchant_name = Column(String, index=True, nullable=True)
    transaction_date = Column(Date, nullable=True)
    total_amount = Column(Numeric(15, 2), nullable=True) # Decimal presisi tinggi

    # Data Mentah AI (PENTING UNTUK SKRIPSI)
    # Menyimpan output mentah PaddleOCR [[x,y], "text", conf]
    ocr_raw_data = Column(JSONB, nullable=True) 
    
    # Metadata Analisis
    confidence_score = Column(Numeric(5, 2), nullable=True) # 0.00 - 1.00
    is_manual_correction = Column(Boolean, default=False)   # Apakah user mengedit hasil AI?
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    items = relationship("TransactionItem", back_populates="transaction", cascade="all, delete-orphan")