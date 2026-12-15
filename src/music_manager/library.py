from pathlib import Path

from .catalog import connect, scan_root


class Library:
    def __init__(self, database, *, initialize=False):
        self.path = Path(database).resolve()
        self.db = connect(self.path, initialize)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    def scan(self, root, *, verify=False):
        return scan_root(self.db, root, verify)

    def songs(self):
        return [
            dict(r)
            for r in self.db.execute("""SELECT s.id song_id,title,artist,album,
            a.sha256,size,duration,format,path,available FROM songs s JOIN assets a ON s.id=a.song_id
            JOIN sources USING(sha256) ORDER BY title,s.id,path""")
        ]
