"""One operator per analysis (stage 2.5): contact_decay is the distance expected, the P(s) curve, slopes and log bins of one
matrix; the balanced curve with its derivative peak is decay_derivative_peak. Both keep the delivery folders they had."""
from tests.helpers.library import shipped

CONTACT_DECAY_ONLY = {'view', 'smooth', 'aggregate_smoothed', 'smooth_sigma', 'intra_only', 'chunksize', 'distances', 'slope_ranges'}
PEAK_ONLY = {'derivative_smoothing_sigma', 'distance_range', 'peak_range', 'peak_mode', 'normalize_at_bp', 'reliability_factor',
             'peak_selection', 'ps_counts', 'ps_bin_ratio', 'ps_min_nvalid', 'ps_noise_window'}


def spec(name):
    return shipped().operators[name].spec


def test_contact_decay_has_one_analysis_and_the_peak_has_its_own_operator():
    assert not shipped().operators['contact_decay'].methods and not shipped().operators['decay_derivative_peak'].methods
    decay, peak = set(spec('contact_decay')['params']), set(spec('decay_derivative_peak')['params'])
    assert 'method' not in decay and 'method' not in peak
    assert CONTACT_DECAY_ONLY <= decay and not PEAK_ONLY & decay
    assert PEAK_ONLY <= peak and not CONTACT_DECAY_ONLY & peak
    assert set(spec('contact_decay')['inputs']) == set(spec('decay_derivative_peak')['inputs']) == {'matrix'}


def test_the_delivery_folders_stay():
    assert {f.split('/')[1] for o in spec('contact_decay')['outputs'].values() for f in o['files'] if f.startswith('result/')} == {'contact_decay'}
    peaks = spec('decay_derivative_peak')['outputs']
    assert set(peaks) == {'curve', 'derivative', 'peaks', 'maxima', 'ps_curve', 'ps_peaks', 'ps_maxima'}
    assert all(f.startswith('result/contact_decay_balanced/') for o in peaks.values() for f in o['files'])
