import json
import unittest
from copy import deepcopy

from church.project import EditError, apply, duration, empty_project, picture_duration, time_text, timeline, validate


def clip(name, length):
    return {'op': 'add_clip', 'path': f'C:/교회 영상/{name}.mp4', 'duration': length, 'kind': 'video'}


def song(length, **fields):
    return {'op': 'add_music', 'path': 'C:/교회 영상/반주.wav', 'duration': length, **fields}


def caption(start, end, words='함께 노래해요'):
    return {'op': 'add_caption', 'at': start, 'end': end, 'text': words}


PHOTO = {'op': 'add_clip', 'kind': 'image', 'path': 'C:/교회 영상/환영.png', 'duration': 5}


class ProjectTest(unittest.TestCase):
    def test_new_projects_are_separate_and_roundtrip_without_io(self):
        original = empty_project()
        commands = [clip('예배', 7.5), {'op': 'add_clip', 'kind': 'image', 'path': 'C:/사진/성탄절.png'}]
        edited = apply(original, commands)
        self.assertEqual(original, empty_project())
        self.assertEqual(duration(edited), 12.5)
        self.assertEqual([row['name'] for row in timeline(edited)], ['예배.mp4', '성탄절.png'])
        self.assertEqual(validate(json.loads(json.dumps(edited))), edited)
        self.assertEqual(apply(original, commands), edited)
        copy = timeline(edited)
        copy[0]['name'] = 'changed'
        self.assertEqual(edited['clips'][0]['name'], '예배.mp4')

    def test_split_preserves_source_bounds_volume_titles_and_sound(self):
        original = apply(empty_project(), [dict(clip('긴 설교', 6.25), start=3), song(15),
                                           caption(4, 5), {'op': 'clip_volume', 'clip': 1, 'volume': .4}])
        edited = apply(original, {'op': 'split'}, position=2.75)
        rows = timeline(edited)
        self.assertEqual([(c['at'], c['end'], c['start'], c['volume']) for c in rows],
                         [(0, 2.75, 3, .4), (2.75, 6.25, 5.75, .4)])
        self.assertNotEqual(rows[0]['id'], rows[1]['id'])
        self.assertEqual(edited['captions'], original['captions'])
        self.assertEqual(edited['music'], original['music'])

    def test_new_transition_shifts_scene_caption_and_refits_bed(self):
        original = apply(empty_project(), [clip('입장', 5), clip('인사', 5), song(20), caption(6, 8)])
        edited = apply(original, {'op': 'transition', 'left': 1, 'duration': 2})
        self.assertEqual([(r['at'], r['end']) for r in timeline(edited)], [(0, 5), (3, 8)])
        self.assertEqual(duration(edited), 8)
        self.assertEqual(edited['music'][0]['duration'], 8)
        self.assertEqual((edited['captions'][0]['at'], edited['captions'][0]['end']), (4, 6))
        restored = apply(edited, {'op': 'transition', 'left': 1, 'right': 2, 'duration': 0})
        self.assertEqual(restored['music'][0]['duration'], 10)
        self.assertEqual(restored['captions'], original['captions'])

    def test_cut_inside_a_dissolve_moves_to_the_nearer_end_of_the_dissolve(self):
        original = apply(empty_project(), [clip('A', 5), clip('B', 4), {'op': 'transition', 'left': 1, 'duration': 1}])
        early = apply(original, {'op': 'split', 'at': 4.3})
        self.assertEqual([(r['at'], r['end']) for r in timeline(early)], [(0, 4), (4, 5), (4, 8)])
        self.assertEqual(early['transitions'][0]['left'], early['clips'][1]['id'])
        late = apply(original, {'op': 'split', 'at': 4.8})
        self.assertEqual([(r['at'], r['end']) for r in timeline(late)], [(0, 5), (4, 5), (5, 8)])
        scoped = apply(original, {'op': 'split', 'at': 4.3, 'clip': 2})
        self.assertEqual([(r['at'], r['end']) for r in timeline(scoped)], [(0, 5), (4, 5), (5, 8)])
        self.assertEqual(picture_duration(apply(original, {'op': 'delete_range', 'start': 1, 'end': 4.3})), 5)
        kept = apply(original, {'op': 'keep_range', 'start': 4.2, 'end': 8})
        self.assertEqual(duration(kept), 4)
        self.assertEqual(kept['transitions'], original['transitions'])

    def test_range_that_lies_inside_one_dissolve_is_refused(self):
        original = apply(empty_project(), [clip('A', 5), clip('B', 4), {'op': 'transition', 'left': 1, 'duration': 1}])
        with self.assertRaisesRegex(EditError, '겹치는'):
            apply(original, {'op': 'delete_range', 'start': 4.2, 'end': 4.4})

    def test_times_are_written_in_hours_minutes_and_seconds(self):
        for seconds, text in {0: '0초', 2.5: '2.5초', 4.366666667: '4.37초', 59.999: '1분', 90: '1분 30초',
                              120: '2분', 2000: '33분 20초', 3725.5: '1시간 2분 5.5초'}.items():
            with self.subTest(seconds=seconds):
                self.assertEqual(time_text(seconds), text)

    def test_caption_near_start_of_second_scene_follows_that_scene_when_dissolve_changes(self):
        original = apply(empty_project(), [clip('입장', 5), clip('첫 마디', 5), caption(5.1, 5.4)])
        dissolved = apply(original, {'op': 'transition', 'left': 1, 'duration': 2})
        self.assertEqual(dissolved['captions'][0]['at'], 3.1)
        restored = apply(dissolved, {'op': 'transition', 'left': 1, 'duration': 0})
        self.assertEqual(restored['captions'], original['captions'])

    def test_middle_cut_ripples_all_tracks_preserving_source_and_fades(self):
        orig = apply(empty_project(), [dict(clip('설교', 12), start=1), song(12, start=4, fit=False),
                                       {'op': 'music_fade', 'fade_in': 8, 'fade_out': 3},
                                       {'op': 'video_fade', 'clip': 1, 'fade_in': 7},
                                       caption(2, 9), caption(10, 12, '마무리')])
        edited = apply(orig, {'op': 'delete_range', 'start': 3, 'end': 6})
        self.assertEqual(duration(edited), 9)
        self.assertEqual([(r['start'], r['duration'], r['at']) for r in timeline(edited)], [(1, 3, 0), (7, 6, 3)])
        self.assertEqual([(c['at'], c['end']) for c in edited['captions']], [(2, 6), (7, 9)])
        first, second = edited['music']
        self.assertEqual((first['at'], first['start'], first['duration']), (0, 4, 3))
        self.assertEqual((second['at'], second['start'], second['duration']), (3, 10, 6))
        self.assertEqual(second['envelope'], {'offset': 6, 'duration': 12, 'fade_in': 8, 'fade_out': 3})
        self.assertEqual(edited['clips'][1]['envelope']['offset'], 6)
        self.assertNotIn('fit_duration', second)
        modified = apply(edited, {'op': 'music_fade', 'music': second['id'], 'fade_in': 1})
        self.assertNotIn('envelope', modified['music'][1])
        nested = apply(edited, {'op': 'keep_range', 'start': 4, 'end': 6})
        self.assertEqual(nested['music'][0]['envelope']['offset'], 7)
        self.assertEqual(nested['music'][0]['start'], 11)

    def test_cuts_keep_background_music_playing_and_end_it_with_the_picture(self):
        orig = apply(empty_project(), [clip('설교', 12), song(20, start=4), song(5, at=8), song(2, at=4)])
        edited = apply(orig, {'op': 'delete_range', 'start': 3, 'end': 7})
        self.assertEqual([(m['at'], m['start'], m['duration'], m['fade_out']) for m in edited['music']],
                         [(0, 4, 8, 2), (4, 0, 4, 0)])
        self.assertTrue(all('fit_duration' in m and 'envelope' not in m for m in edited['music']))
        self.assertEqual(duration(edited), 8)
        head = apply(orig, {'op': 'delete_range', 'start': 0, 'end': 2})
        self.assertEqual([(m['at'], m['start'], m['duration']) for m in head['music']],
                         [(0, 4, 10), (6, 0, 4), (2, 0, 2)])
        faded = apply(orig, [{'op': 'music_fade', 'music': 1, 'fade_out': 3},
                             {'op': 'delete_range', 'start': 3, 'end': 7}])
        self.assertEqual(faded['music'][0]['fade_out'], 3)

    def test_audio_only_cut_still_removes_the_sound(self):
        cut = apply(empty_project(), [song(12), {'op': 'delete_range', 'start': 3, 'end': 6}])
        self.assertEqual([(m['at'], m['start'], m['duration']) for m in cut['music']], [(0, 0, 3), (3, 6, 6)])
        self.assertEqual(duration(cut), 9)

    def test_music_added_at_the_picture_end_moves_inside_the_picture(self):
        base = apply(empty_project(), [clip('설교', 12)])
        added = apply(base, song(20), position=12)
        self.assertEqual([(m['at'], m['duration']) for m in added['music']], [(0, 12)])
        self.assertEqual(duration(added), 12)
        queued = apply(base, [song(5), song(20)], position=12)
        self.assertEqual([(m['at'], m['duration']) for m in queued['music']], [(0, 5), (5, 7)])
        self.assertEqual(duration(queued), 12)
        with self.assertRaisesRegex(EditError, '넣을 자리가 없습니다'):
            apply(added, song(3), position=12)

    def test_trim_can_keep_or_remove_everything_but_never_changes_sources(self):
        original = apply(empty_project(), [clip('촬영본', 8), song(11), caption(3, 8),
                                           {'op': 'video_fade', 'fade_out': 4}])
        kept = apply(original, {'op': 'keep_range', 'start': 4, 'end': 6})
        self.assertEqual(kept['clips'][0]['start'], 4)
        self.assertEqual((kept['music'][0]['start'], kept['music'][0]['duration']), (0, 2))
        self.assertEqual(kept['fade_out'], 2)
        self.assertEqual(duration(kept), 2)
        cleared = apply(original, {'op': 'delete_range', 'start': 0, 'end': 8})
        self.assertEqual(cleared, empty_project())
        self.assertEqual(original['clips'][0]['duration'], 8)

    def test_reordering_moves_caption_with_scene_and_drops_unattached_transition(self):
        original = apply(empty_project(), [clip('A', 3), clip('B', 5), clip('C', 2),
                                           {'op': 'transition', 'left': 2, 'duration': 1},
                                           caption(4, 5), song(20)])
        edited = apply(original, {'op': 'move_clip', 'clip': 'clip2', 'to': 1})
        self.assertEqual([c['name'] for c in edited['clips']], ['B.mp4', 'A.mp4', 'C.mp4'])
        self.assertEqual(edited['transitions'], [])
        self.assertEqual((edited['captions'][0]['at'], edited['captions'][0]['end']), (1, 2))
        self.assertEqual(edited['music'][0]['duration'], 10)
        inserted = apply(edited, dict(clip('도입', 2), index=1))
        self.assertEqual(inserted['captions'][0]['at'], 3)

    def test_picture_added_at_the_playhead_splits_the_scene_and_moves_what_follows(self):
        original = apply(empty_project(), [
            clip('설교', 10), clip('찬양', 6), song(40), song(3, at=12, fit=False),
            caption(2, 3), caption(12, 13, '찬양'),
            {'op': 'set_title', 'text': '주일 예배', 'at': 1, 'end': 6},
            {'op': 'set_title', 'text': '찬양', 'at': 11, 'end': 13},
            {'op': 'set_effect', 'kind': 'light', 'at': 0, 'end': 16}])
        edited = apply(original, dict(PHOTO, at=4.37))
        self.assertEqual([(r['name'], r['at'], r['end'], r['start']) for r in timeline(edited)],
                         [('설교.mp4', 0, 4.37, 0), ('환영.png', 4.37, 9.37, 0),
                          ('설교.mp4', 9.37, 15, 4.37), ('찬양.mp4', 15, 21, 0)])
        self.assertEqual([(m['at'], m['duration']) for m in edited['music']], [(0, 21), (17, 3)])
        self.assertEqual([(c['at'], c['end']) for c in edited['captions']], [(2, 3), (17, 18)])
        self.assertEqual([(t['at'], t['end']) for t in edited['titles'] + edited['effects']],
                         [(1, 11), (16, 18), (0, 21)])

    def test_picture_added_at_the_start_keeps_what_starts_there_playing_over_it(self):
        original = apply(empty_project(), [clip('설교', 10), song(40), caption(1, 2),
                                           {'op': 'set_title', 'text': '주일 예배', 'at': 0, 'end': 3}])
        added = apply(original, dict(PHOTO, at=0))
        self.assertEqual([r['name'] for r in timeline(added)], ['환영.png', '설교.mp4'])
        self.assertEqual([(m['at'], m['duration']) for m in added['music']], [(0, 15)])
        self.assertEqual((added['titles'][0]['at'], added['titles'][0]['end']), (0, 8))
        self.assertEqual((added['captions'][0]['at'], added['captions'][0]['end']), (6, 7))

    def test_picture_added_at_a_cut_or_within_a_frame_of_it_makes_no_new_scene(self):
        cut = apply(empty_project(), [clip('설교', 10), {'op': 'split', 'at': 4.37}])
        for at in (4.37, 4.39, 4.35):
            with self.subTest(at=at):
                self.assertEqual([(r['name'], r['at'], r['end']) for r in timeline(apply(cut, dict(PHOTO, at=at)))],
                                 [('설교.mp4', 0, 4.37), ('환영.png', 4.37, 9.37), ('설교.mp4', 9.37, 15)])
        for at in (10, 9.99):
            with self.subTest(at=at):
                self.assertEqual([r['name'] for r in timeline(apply(cut, dict(PHOTO, at=at)))],
                                 ['설교.mp4', '설교.mp4', '환영.png'])

    def test_picture_added_inside_a_dissolve_goes_between_the_two_scenes(self):
        original = apply(empty_project(), [clip('A', 5), clip('B', 4), {'op': 'transition', 'left': 1, 'duration': 1},
                                           song(3, at=6, fit=False), caption(6, 7)])
        for at in (4, 4.5, 5):
            with self.subTest(at=at):
                added = apply(original, dict(PHOTO, at=at))
                self.assertEqual([(r['name'], r['at'], r['end']) for r in timeline(added)],
                                 [('A.mp4', 0, 5), ('환영.png', 5, 10), ('B.mp4', 10, 14)])
                self.assertEqual(added['transitions'], [])
                self.assertEqual((added['music'][0]['at'], added['captions'][0]['at']), (12, 12))

    def test_picture_added_with_a_dissolve_blends_into_both_neighbours_and_moves_what_follows(self):
        original = apply(empty_project(), [
            clip('설교', 10), clip('찬양', 6), song(3, at=12, fit=False), caption(12, 13, '찬양'),
            {'op': 'set_title', 'text': '찬양', 'at': 11, 'end': 13}])
        added = apply(original, dict(PHOTO, at=4.37, dissolve=0.5))
        rows = timeline(added)
        self.assertEqual([(r['name'], r['at'], r['end']) for r in rows],
                         [('설교.mp4', 0, 4.37), ('환영.png', 3.87, 8.87), ('설교.mp4', 8.37, 14), ('찬양.mp4', 14, 20)])
        self.assertEqual([(t['left'], t['right'], t['duration']) for t in added['transitions']],
                         [(rows[0]['id'], rows[1]['id'], 0.5), (rows[1]['id'], rows[2]['id'], 0.5)])
        self.assertEqual((added['music'][0]['at'], added['captions'][0]['at'], added['titles'][0]['at']), (16, 16, 15))

    def test_video_added_after_the_last_scene_dissolves_from_it(self):
        added = apply(empty_project(), [clip('설교', 10), dict(clip('찬양', 6), at=10, dissolve=0.5)])
        self.assertEqual([(r['name'], r['at'], r['end']) for r in timeline(added)],
                         [('설교.mp4', 0, 10), ('찬양.mp4', 9.5, 15.5)])
        self.assertEqual([t['duration'] for t in added['transitions']], [0.5])

    def test_dissolve_is_left_out_where_a_scene_is_too_short_for_it(self):
        near_start = apply(empty_project(), [clip('설교', 10), dict(PHOTO, at=0.3, dissolve=0.5)])
        rows = timeline(near_start)
        self.assertEqual([(r['name'], r['at'], r['end']) for r in rows],
                         [('설교.mp4', 0, 0.3), ('환영.png', 0.3, 5.3), ('설교.mp4', 4.8, 14.5)])
        self.assertEqual([(t['left'], t['right']) for t in near_start['transitions']], [(rows[1]['id'], rows[2]['id'])])
        busy = apply(empty_project(), [clip('A', 5), clip('B', 0.8), {'op': 'transition', 'left': 1, 'duration': 0.5},
                                       dict(PHOTO, at=5.3, dissolve=0.5)])
        self.assertEqual([(r['name'], r['at']) for r in timeline(busy)], [('A.mp4', 0), ('B.mp4', 4.5), ('환영.png', 5.3)])
        self.assertEqual(len(busy['transitions']), 1)

    def test_picture_added_where_a_dissolve_was_split_blends_into_the_next_scene(self):
        original = apply(empty_project(), [clip('A', 5), clip('B', 4), {'op': 'transition', 'left': 1, 'duration': 1}])
        for edge in (4, 5):
            with self.subTest(edge=edge):
                rows = timeline(apply(original, [{'op': 'split', 'at': edge}, dict(PHOTO, at=edge, dissolve=0.5)]))
                photo = [r['name'] for r in rows].index('환영.png')
                self.assertEqual((rows[photo]['at'], rows[photo]['end'], rows[photo + 1]['name'], rows[photo + 1]['at'],
                                  rows[-1]['end']), (4.5, 9.5, 'B.mp4', 9, 13))

    def test_explicit_clip_remove_keeps_neighbor_source_and_closes_only_lost_time(self):
        original = apply(empty_project(), [clip('A', 5), clip('B', 6), clip('C', 4),
                                           {'op': 'transition', 'left': 1, 'duration': 1},
                                           {'op': 'transition', 'left': 2, 'duration': 2},
                                           caption(9, 10, 'C'), song(20)])
        edited = apply(original, {'op': 'remove_clip', 'clip': 2})
        self.assertEqual([(r['name'], r['at'], r['start']) for r in timeline(edited)], [('A.mp4', 0, 0), ('C.mp4', 5, 0)])
        self.assertEqual((duration(original), duration(edited)), (12, 9))
        self.assertEqual(edited['captions'][0]['at'], 6)
        self.assertEqual([(m['at'], m['start'], m['duration']) for m in edited['music']], [(0, 0, 9)])

    def test_invalid_batch_does_not_leak_any_edits(self):
        original = apply(empty_project(), [clip('A', 4), clip('B', 6)])
        snapshot = deepcopy(original)
        for operations in [
            [{'op': 'split', 'at': 1}, {'op': 'music_volume', 'volume': .5}],
            [dict(clip('C', 3), id='clip1'), {'op': 'remove_clip', 'clip': 3}],
            [{'op': 'transition', 'left': 2, 'right': 1, 'duration': 1}],
            [{'op': 'keep_range', 'start': 2, 'end': 15}],
            [{'op': 'add_clip', 'path': '../성경.png', 'kind': 'image'}],
            [{'op': 'add_clip', 'path': 'C:/a', 'kind': 'unknown', 'duration': 5}, {'op': 'remove_clip', 'clip': 3}],
            [{'op': 'video_fade', 'fade_in': float('nan')}],
            [{'op': 'split', 'at': 10 ** 1000}],
            [{'op': 'remove_clip', 'clip': True}],
            [caption(1, 1)],
        ]:
            with self.subTest(operations=operations), self.assertRaises(EditError):
                apply(original, operations)
            self.assertEqual(original, snapshot)

    def test_audio_only_independent_tracks_and_caption_selection(self):
        p = apply(empty_project(), [song(12, at=3, fit=False), caption(2, 3), caption(3, 4)])
        self.assertEqual((picture_duration(p), duration(p)), (0, 15))
        p = apply(p, [{'op': 'music_volume', 'volume': .3}, {'op': 'music_fade', 'fade_out': 2},
                      {'op': 'edit_caption', 'text': '아멘'}], position=3.2)
        self.assertEqual((p['music'][0]['volume'], p['music'][0]['fade_out']), (.3, 2))
        self.assertEqual(p['captions'][1]['text'], '아멘')
        p = apply(p, [{'op': 'remove_music'}, {'op': 'remove_caption', 'caption': 2}])
        self.assertEqual(duration(p), 3)

    def test_audio_first_project_refits_as_pictures_arrive(self):
        p = apply(empty_project(), [song(12), {'op': 'video_fade', 'fade_out': 8}])
        p = apply(p, [clip('A', 2), clip('B', 3)])
        self.assertEqual(p['music'][0]['duration'], 5)
        self.assertEqual(p['fade_out'], 2)
        self.assertEqual(duration(p), 5)

    def test_legacy_rows_without_optional_per_clip_fields(self):
        original = empty_project()
        original['clips'].append({'id': 'old-id', 'kind': 'video', 'name': '원본', 'path': 'C:/a.mp4', 'start': 0, 'duration': 5})
        self.assertEqual(apply(original, {'op': 'split', 'at': 2})['clips'][1]['start'], 2)
        with self.assertRaises(EditError):
            validate({**original, 'transitions': [{'left': 'old-id', 'right': [], 'duration': 2}]})


    def test_media_paths_must_be_plain_files_on_this_pc(self):
        for path in (r'\127.0.0.1\예배\찬양.mp4', '//127.0.0.1/예배/찬양.mp4', r'\?\UNC\127.0.0.1\예배\찬양.mp4',
                     '/예배/찬양.mp4', 'C:/교회 영상/찬양.mp4" -o "C:/교회 영상/시작.bat'):
            with self.subTest(path=path):
                with self.assertRaisesRegex(EditError, 'PC'):
                    apply(empty_project(), {**clip('찬양', 5), 'path': path})
                saved = apply(empty_project(), clip('찬양', 5))
                saved['clips'][0]['path'] = path
                with self.assertRaisesRegex(EditError, 'PC'):
                    validate(saved)


if __name__ == '__main__':
    unittest.main()
