# Shared Steam review response validation.
def review_page(raw, headers, languages):
    """Validate the response; Steam omits an empty repeated protobuf field."""
    if headers.get('X-eresult') not in (None, '1'):
        raise ValueError('Unsuccessful API result: ' + str(headers.get('X-eresult')))
    data = raw.get('response', raw)
    if not isinstance(data, dict):
        raise ValueError('Response is not an object')
    if 'reviews' not in data:
        summary = data.get('query_summary')
        # Do not interpret an arbitrary malformed/failed response as exhaustion.
        if (headers.get('X-eresult') == '1' and isinstance(summary, dict)
                and summary.get('num_reviews') == 0 and data.get('cursor')
                and type(data.get('total_matching')) is int and data['total_matching'] >= 0):
            data = dict(data, reviews=[])
        else:
            raise ValueError('Response has no review list')
    if not isinstance(data['reviews'], list):
        raise ValueError('Response has no review list')
    excluded = {}
    accepted = []
    for row in data['reviews']:
        if not isinstance(row, dict) or not row.get('recommendationid'):
            raise ValueError('Missing review ID')
        language = row.get('language')
        if not isinstance(language, str) or not language:
            raise ValueError('Missing review language')
        if language in languages:
            accepted.append(row)
        else:
            excluded[language] = excluded.get(language, 0) + 1
    return data, accepted, excluded
