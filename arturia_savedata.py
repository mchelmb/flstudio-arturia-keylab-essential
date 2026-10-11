import mixer
import debug

class SaveData:
    """ Provides a way to bundle data into an FL Studio project output file.

    SaveData takes advantage of the fact that pattern/mixer names in FL Studio do not have any character limitation.
    As such, we can just encode a very long string for all the data we want to save into the name of a new pattern
    track.
    """
    def __init__(self):
        self._datastore = {}
        self._last_state = ''

    def _get_pattern_name(self):
        return 'DO NOT EDIT:SAVEDATA|'

    @staticmethod
    def _track(self=None):
        # mixer.trackCount() includes the special 'Current' utility track as its LAST index, which
        # is not a real track (FL warns 'Invalid mixer track nr' and the name never sticks). The
        # last real track is therefore trackCount() - 2.
        return max(1, mixer.trackCount() - 2)

    def _is_data_stale(self):
        return self._last_state != self._find_data()

    def _find_data(self):
        prefix = self._get_pattern_name()
        name = mixer.getTrackName(self._track())
        if name.startswith(prefix):
            line = name[len(prefix):]
            self._last_state = line
            return line
        return ''

    def _set_data(self, line):
        mixer.setTrackName(self._track(), self._get_pattern_name() + line)

    def _encode_as_str(self):
        items = []
        for key, int_values in self._datastore.items():
            items.append('%s:%s' % (str(key), '|'.join([str(i) for i in int_values])))
        return ','.join(items)

    def _decode_from_str(self, line):
        result = {}
        for token in line.split(','):
            values = token.split(':', 1)
            if not values:
                continue
            key = values[0]
            data = values[-1]
            if not key or not data:
                continue
            values = [int(v) for v in data.split('|')]
            result[key] = values
        return result

    def Load(self):
        # Find first track with given prefix name
        if not self._is_data_stale():
            return
        debug.log('SaveData', 'Loading project data')
        line = self._find_data()
        self._datastore = self._decode_from_str(line)

    def Commit(self):
        """Writes the datastore into the last mixer track's name, then reads it back to verify.
        Returns True only if the project now really holds the data."""
        line = self._encode_as_str()
        try:
            track = self._track()
            self._set_data(line)
            ok = mixer.getTrackName(track).startswith(self._get_pattern_name())
            if ok:
                self._last_state = line
                debug.status('Project', 'SAVED: mixer track %d name updated (%d bytes, verified)'
                             % (track, len(line)))
            else:
                debug.status('Project', 'SAVE FAILED: mixer track %d name did not change '
                             '(trackCount=%d)' % (track, mixer.trackCount()))
            return ok
        except Exception as e:
            debug.status('Project', 'SAVE FAILED: %s' % repr(e))
            return False

    def Get(self, key):
        if key not in self._datastore:
            self._datastore[key] = []
        return self._datastore[key]

    def Put(self, key, int_values):
        self._datastore[key] = int_values

    def ContainsNonEmpty(self, key):
        return key in self._datastore and self._datastore[key]
