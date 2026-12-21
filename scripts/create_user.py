from getpass import getpass

from pydantic import EmailStr, TypeAdapter

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import Restaurant, Rider, User, UserRole


def main():
    name = input("Name: ").strip()

    if not 1 <= len(name) <= 100:
        raise ValueError("Name must contain 1–100 characters")

    email = TypeAdapter(EmailStr).validate_python(input("Email: ").strip().lower())

    role = UserRole(input("Role: ").strip().lower())

    password = getpass("Password: ")

    if not 12 <= len(password) <= 256:
        raise ValueError("Password must contain 12–256 characters")
    if len(email) > 255:
        raise ValueError("Email must contain at most 255 characters")

    with SessionLocal.begin() as db:

        user = User(
            name=name,
            email=email,
            role=role.value,
            password_hash=hash_password(password),
        )

        db.add(user)
        db.flush()

        if role == UserRole.RIDER:
            db.add(Rider(user_id=user.id))

        elif role == UserRole.RESTAURANT:
            db.add(
                Restaurant(
                    user_id=user.id,
                    latitude=28.4089,
                    longitude=77.3178,
                )
            )

        user_id = user.id

    print("Created user:", user_id)


if __name__ == "__main__":
    main()
