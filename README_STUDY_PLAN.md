Study Plan: DB reset instructions

If you add the new `Assignment` model but the table does not appear, SQLite may need the database recreated.

Quick steps to reset the development database (this will delete all data):

1) Stop the running Flask app.
2) Delete the SQLite file:

```powershell
Remove-Item instance\campusconnect.db -Force
```

3) Recreate tables by running:

```powershell
python -c "from app import create_app; from models import db; app=create_app(); with app.app_context(): db.create_all(); print('DB created')"
```

4) Start the app:

```powershell
python app.py
```

If you need a safer migration (preserve data), use a proper migration tool such as Alembic / Flask-Migrate; I can add a migration script if you'd like.
