"""Give a saved voice its real name. Usage: python rename_voice.py <profiles.npz> "New voice 1" "Rahul"
If the new name already has a profile, the two are merged."""
import sys
import numpy as np

path, old, new = sys.argv[1:4]
saved = np.load(path)
names = [new if str(n) == old else str(n) for n in saved['names']]
if old not in [str(n) for n in saved['names']]:
  sys.exit(f'No voice called "{old}" in {path}')
np.savez(path, vectors=saved['vectors'], names=np.array(names))
print(f'Renamed "{old}" to "{new}"')
