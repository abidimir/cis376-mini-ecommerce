"""Entry point: `python app.py` for development, and the app that Vercel serves."""

import os

from mini_shop.main import app


if os.getenv("AUTO_SEED") == "1":
    # Hosted demo: create the tables and sample data when the server starts.
    from seed import create_tables, seed_data

    create_tables()
    seed_data()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=True)
