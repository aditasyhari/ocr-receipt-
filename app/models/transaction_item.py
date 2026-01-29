from sqlalchemy import Column, Integer, String, Numeric, ForeignKey
from sqlalchemy.orm import relationship
from app.models.base import Base

class TransactionItem(Base):
    __tablename__ = "transaction_items"

    id = Column(Integer, primary_key=True, index=True)
    
    # Relasi ke Transaction (Induknya)
    transaction_id = Column(Integer, ForeignKey("transactions.id", ondelete="CASCADE"))
    
    # Detail Barang
    item_name = Column(String, nullable=False)  # Contoh: "Indomilk UHT Coklat"
    quantity = Column(Integer, default=1)       # Contoh: 2
    price = Column(Numeric(15, 2), default=0)   # Harga satuan (opsional jika susah didapat)
    total_price = Column(Numeric(15, 2), nullable=False) # Harga total baris ini
    
    # Kategori (Nanti bisa diisi otomatis pakai AI Text Classification)
    category = Column(String, nullable=True) # Contoh: "F&B", "Hygiene", "Rokok"

    # Back Reference
    transaction = relationship("Transaction", back_populates="items")