"""
Promote an existing user to admin (admins can upload/delete documents and
open the analytics dashboard).

Sign up through the web UI first, then run from the project root:

    python -m scripts.create_admin <username>
"""
import sys

from dotenv import load_dotenv
from flask import Flask

load_dotenv()

import config
from extensions import db
from models.models import User


def main():
    if len(sys.argv) != 2:
        print("Usage: python -m scripts.create_admin <username>")
        sys.exit(1)
    username = sys.argv[1]

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = config.DATABASE_URL
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db.init_app(app)

    with app.app_context():
        user = User.query.filter_by(username=username).first()
        if not user:
            print(f"No user named '{username}'. Sign up in the web UI first.")
            sys.exit(1)
        user.is_admin = True
        db.session.commit()
        print(f"'{username}' is now an admin. Log out and back in to see admin controls.")


if __name__ == "__main__":
    main()
