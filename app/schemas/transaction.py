from pydantic import BaseModel
from typing import Optional, List


class TransactionBase(BaseModel):
    type: str
    amt: int
    date: str
    time: str = "13:00"
    cat: Optional[str] = None
    sub: Optional[str] = None
    acc: str
    to_acc: Optional[str] = None
    item_id: Optional[str] = None
    note: Optional[str] = ""          # null allowed: hidden+encrypted rows send no plaintext
    tags: List[str] = []
    hidden: bool = False
    oneoff: bool = False
    pre_plan: bool = False
    enc_note: Optional[str] = None    # HIS-18: base64 ciphertext, server never decrypts
    enc_photo: Optional[str] = None


class TransactionCreate(TransactionBase):
    id: Optional[str] = None   # ignored: the server always generates uuid4().hex
    rec_id: Optional[str] = None


class TransactionUpdate(BaseModel):
    type: Optional[str] = None
    amt: Optional[int] = None
    date: Optional[str] = None
    time: Optional[str] = None
    cat: Optional[str] = None
    sub: Optional[str] = None
    acc: Optional[str] = None
    to_acc: Optional[str] = None
    item_id: Optional[str] = None
    note: Optional[str] = None
    tags: Optional[List[str]] = None
    hidden: Optional[bool] = None
    oneoff: Optional[bool] = None
    rec_id: Optional[str] = None
    enc_note: Optional[str] = None
    enc_photo: Optional[str] = None


class TransactionOut(TransactionBase):
    id: str
    note: Optional[str] = ""
    tags: Optional[List[str]] = []
    rec_id: Optional[str] = None

    class Config:
        from_attributes = True
