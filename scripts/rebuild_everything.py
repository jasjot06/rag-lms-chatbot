"""
Bulk-ingest (or re-ingest) every PDF in the documents/ folder into ChromaDB
and the Neo4j knowledge graph, without going through the web upload flow.

Run from the project root, with Redis, PostgreSQL, Neo4j and ChromaDB running:

    python -m scripts.rebuild_everything                         # everything in documents/
    python -m scripts.rebuild_everything --from sample_documents # copy the sample corpus in first

Re-running is safe: unchanged files are skipped by the incremental record
manager. If an admin user exists, each file is also registered under that
admin so it shows up in the admin document list.
"""
import argparse
import os
import shutil

from app import app
from ingest import ingest_documents

DOCUMENTS_FOLDER = "documents"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="source", help="folder to copy PDFs from into documents/ before ingesting")
    args = parser.parse_args()

    os.makedirs(DOCUMENTS_FOLDER, exist_ok=True)
    if args.source:
        for name in os.listdir(args.source):
            if name.lower().endswith(".pdf"):
                shutil.copy2(os.path.join(args.source, name), os.path.join(DOCUMENTS_FOLDER, name))
                print(f"📄 Copied {name} -> {DOCUMENTS_FOLDER}/")

    files = sorted(
        f for f in os.listdir(DOCUMENTS_FOLDER)
        if f.lower().endswith(".pdf") and os.path.isfile(os.path.join(DOCUMENTS_FOLDER, f))
    )
    print(f"Found {len(files)} PDF files to ingest.")

    with app.app_context():
        from models.models import User
        from routes.admin import save_processed_file_info

        admin = User.query.filter_by(is_admin=True).first()
        if not admin:
            print("ℹ️ No admin user yet — files will be indexed but not listed in the admin "
                  "dashboard until app.py restarts after you create one.")

        for i, filename in enumerate(files, 1):
            print(f"\n{'=' * 60}\n[{i}/{len(files)}] Ingesting: {filename}\n{'=' * 60}")
            try:
                chunk_counts = ingest_documents(filename) or {}
                if admin and chunk_counts:
                    save_processed_file_info(
                        admin.id, filename, os.path.join(DOCUMENTS_FOLDER, filename),
                        chunk_count=chunk_counts.get(filename, 0),
                    )
            except Exception as e:
                print(f"⚠️ Failed to ingest {filename}: {e}")

    print("\nDone.")


if __name__ == "__main__":
    main()
