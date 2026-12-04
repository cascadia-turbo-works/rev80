"""Split trees (rev80.splits): split, close, ratios, normal form, storage."""

import pytest

from rev80 import splits
from rev80.splits import H, V, Split


def test_a_frame_split_side_by_side_becomes_two_equal_columns():
    assert splits.split_frame(None, 0, H) == Split(H, (1, 1), (None, None))


def test_a_split_in_the_parent_direction_adds_a_sibling_that_shares_the_size():
    tree = Split(H, (1, 3), (None, None))
    assert splits.split_frame(tree, 1, H) == Split(H, (1, 1.5, 1.5), (None, None, None))


def test_a_split_across_the_parent_direction_nests_a_split():
    tree = Split(H, (1, 1), (None, None))
    out = splits.split_frame(tree, 1, V)
    assert out == Split(H, (1, 1), (None, Split(V, (1, 1), (None, None))))
    assert splits.n_frames(out) == 3


def test_the_new_frame_follows_the_split_frame_in_depth_first_order():
    # 2x2: frames 0 1 / 2 3. Split frame 0 stacked: the new frame is 1.
    tree = splits.from_rows(((1, (1, 1)), (1, (1, 1))))
    out = splits.split_frame(tree, 0, V)
    assert out.children[0].children[0] == Split(V, (1, 1), (None, None))
    assert splits.n_frames(out) == 5


def test_close_gives_the_size_to_the_frame_before():
    tree = Split(H, (1, 2, 3), (None, None, None))
    assert splits.close_frame(tree, 1) == Split(H, (3, 3), (None, None))
    assert splits.close_frame(tree, 0) == Split(H, (3, 3), (None, None))


def test_close_of_one_of_two_frames_leaves_one_frame():
    assert splits.close_frame(Split(V, (1, 1), (None, None)), 1) is None


def test_close_merges_a_collapsed_split_into_a_parent_of_its_direction():
    # H(a, V(b, H(c, d))): close b; H(c, d) joins the outer H at b's place.
    tree = Split(H, (1, 1), (None, Split(V, (1, 1), (None, Split(H, (1, 3), (None, None))))))
    out = splits.close_frame(tree, 1)
    assert out == Split(H, (1, 0.25, 0.75), (None, None, None))


def test_the_only_frame_cannot_be_closed():
    with pytest.raises(ValueError):
        splits.close_frame(None, 0)


def test_with_ratios_sets_the_split_at_a_path():
    tree = Split(H, (1, 1), (None, Split(V, (1, 1), (None, None))))
    out = splits.with_ratios(tree, (1,), (300, 500))
    assert out.children[1].ratios == (300.0, 500.0)
    assert out.ratios == (1.0, 1.0)


def test_matches_compares_shares_not_numbers():
    assert splits.matches(Split(H, (1, 3), (None, None)), Split(H, (250, 750), (None, None)))
    assert not splits.matches(Split(H, (1, 3), (None, None)), Split(H, (1, 1), (None, None)))
    assert not splits.matches(Split(H, (1, 1), (None, None)), Split(V, (1, 1), (None, None)))


def test_a_stored_tree_reads_back():
    tree = Split(V, (1, 2), (Split(H, (1, 3), (None, None)), None))
    assert splits.matches(splits.from_list(splits.to_list(tree)), tree)


@pytest.mark.parametrize('raw', [
    ['x', [1, 1], [None, None]],             # unknown direction
    ['h', [1], [None]],                      # one child
    ['h', [1, 0], [None, None]],             # zero ratio
    ['h', [1, 'a'], [None, None]],           # not a number
    ['h', [1, 1], [None, 'frame']],          # bad child
    'h',
])
def test_a_bad_stored_tree_raises(raw):
    with pytest.raises(ValueError):
        splits.from_list(raw)


def test_from_rows_gives_the_preset_tree():
    assert splits.from_rows(((1, (1,)),)) is None
    assert splits.from_rows(((1, (1, 1)), (1, (1,)))) == Split(
        V, (1, 1), (Split(H, (1, 1), (None, None)), None))
