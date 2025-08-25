from sqlalchemy import create_engine, Column, Integer, String, Boolean, Text, DateTime, BigInteger
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from datetime import datetime
import os

DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///movie_bot.db')

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    
    id = Column(BigInteger, primary_key=True, index=True)
    username = Column(String, nullable=True)
    first_name = Column(String, nullable=True)
    last_name = Column(String, nullable=True)
    is_admin = Column(Boolean, default=False)
    joined_at = Column(DateTime, default=datetime.utcnow)
    is_subscribed = Column(Boolean, default=False)

class Movie(Base):
    __tablename__ = "movies"
    
    id = Column(Integer, primary_key=True, index=True)
    code = Column(String, unique=True, index=True)
    title = Column(String, nullable=True)
    file_id = Column(String, nullable=False)
    info = Column(Text, nullable=True)
    added_by = Column(BigInteger, nullable=False)
    added_at = Column(DateTime, default=datetime.utcnow)

class RequiredChannel(Base):
    __tablename__ = "required_channels"
    
    id = Column(Integer, primary_key=True, index=True)
    channel_id = Column(String, nullable=False)
    channel_name = Column(String, nullable=True)
    added_at = Column(DateTime, default=datetime.utcnow)

class BroadcastMessage(Base):
    __tablename__ = "broadcast_messages"
    
    id = Column(Integer, primary_key=True, index=True)
    message = Column(Text, nullable=False)
    sent_by = Column(BigInteger, nullable=False)
    sent_at = Column(DateTime, default=datetime.utcnow)
    users_count = Column(Integer, default=0)

# Database functions
def create_tables():
    Base.metadata.create_all(bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_user(db, user_id: int):
    return db.query(User).filter(User.id == user_id).first()

def create_user(db, user_id: int, username: str = None, first_name: str = None, last_name: str = None):
    db_user = User(
        id=user_id,
        username=username,
        first_name=first_name,
        last_name=last_name
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user

def update_user_subscription(db, user_id: int, is_subscribed: bool):
    user = get_user(db, user_id)
    if user:
        user.is_subscribed = is_subscribed
        db.commit()
    return user

def get_movie_by_code(db, code: str):
    return db.query(Movie).filter(Movie.code == code).first()

def create_movie(db, code: str, file_id: str, title: str = None, info: str = None, added_by: int = None):
    db_movie = Movie(
        code=code,
        title=title,
        file_id=file_id,
        info=info,
        added_by=added_by
    )
    db.add(db_movie)
    db.commit()
    db.refresh(db_movie)
    return db_movie

def delete_movie(db, code: str):
    movie = get_movie_by_code(db, code)
    if movie:
        db.delete(movie)
        db.commit()
        return True
    return False

def get_all_movies(db):
    return db.query(Movie).all()

def get_required_channels(db):
    return db.query(RequiredChannel).all()

def add_required_channel(db, channel_id: str, channel_name: str = None):
    channel = RequiredChannel(channel_id=channel_id, channel_name=channel_name)
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return channel

def remove_required_channel(db, channel_id: str):
    channel = db.query(RequiredChannel).filter(RequiredChannel.channel_id == channel_id).first()
    if channel:
        db.delete(channel)
        db.commit()
        return True
    return False

def get_all_users(db):
    return db.query(User).all()

def make_admin(db, user_id: int):
    user = get_user(db, user_id)
    if user:
        user.is_admin = True
        db.commit()
    return user

def remove_admin(db, user_id: int):
    user = get_user(db, user_id)
    if user:
        user.is_admin = False
        db.commit()
    return user

def is_admin(db, user_id: int):
    user = get_user(db, user_id)
    return user and user.is_admin

def save_broadcast(db, message: str, sent_by: int, users_count: int):
    broadcast = BroadcastMessage(
        message=message,
        sent_by=sent_by,
        users_count=users_count
    )
    db.add(broadcast)
    db.commit()
    return broadcast