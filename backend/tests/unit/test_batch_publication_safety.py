"""Bulk import must not turn unreviewed or rejected rows into published facts."""
from scripts.import_member2_kp import request_publication


def test_publication_request_preserves_review_and_excludes_unapproved_rows():
    source = [dict(code=f'KP-TEST-{i}', verify_status=review, status='draft')
              for i, review in enumerate(('passed', 'pending', 'doubted', 'rejected'))]
    result = request_publication(source)
    assert [r['verify_status'] for r in result] == ['passed', 'pending', 'doubted', 'rejected']
    assert [r['status'] for r in result] == ['published', 'draft', 'draft', 'draft']
    assert all(r['status'] == 'draft' for r in source)
