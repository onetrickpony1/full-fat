"""Full Fat's own records (state.json)."""
import threading

from full_fat import state


def test_two_saves_at_once_keep_both_changes():
    """A fixed temp name made one save fail with FileNotFoundError, and a read-modify-write without a lock lost
    the other's change."""
    errors = []

    def save(i):
        for n in range(200):
            try:
                state.save({f"k{i}": n})
            except Exception as e:  # noqa: BLE001
                errors.append(e)
    ts = [threading.Thread(target=save, args=(i,)) for i in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors and state.load() == {"k0": 199, "k1": 199, "k2": 199}
    assert not list(state.config_dir().glob("*.tmp"))
