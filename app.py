"""Entry point: `python app.py`, or `flask run` with FLASK_APP=app."""
from mijndnamedicatiepas import create_app

app = create_app()

if __name__ == "__main__":
    app.run(debug=True)
