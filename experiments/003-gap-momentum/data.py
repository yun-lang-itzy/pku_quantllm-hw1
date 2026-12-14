import collections, datetime, hashlib, pickle, sys
from pathlib import Path
import pyarrow as pa
import pandas as pd

class Restricted(pickle.Unpickler):
    def find_class(self, module, name):
        return {('collections','defaultdict'):collections.defaultdict,
                ('builtins','list'):list, ('datetime','datetime'):datetime.datetime}[module,name]

def load(path):
    base, filters = [Path(path)/f for f in ('base_dataset.pkl','filters.pkl')]
    hashes = {f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in (base, filters)}
    with base.open('rb') as file:
        file.seek(116)  # embedded Arrow stream in this specific course snapshot
        table = pa.ipc.open_stream(file).read_all()
    with filters.open('rb') as file:
        periods = Restricted(file).load()
    df = table.drop(['open_interest','vwap']).to_pandas()
    return df, periods, hashes

if __name__ == '__main__':
    d,p,h=load(sys.argv[1])
    print(h,len(d),d.datetime.min(),d.datetime.max(),d.vt_symbol.nunique(),len(p),next(iter(p.values())),d.duplicated(['datetime','vt_symbol']).sum(),d.turnover.describe())
