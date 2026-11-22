from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'hadoop'))
from review_nlp import candidates, aspect_analysis, topic_analysis


class Predictor:
    def predict(self,texts):
        return [{'polarity':'positive' if '好' in text else 'negative','model_score':.95 if '一般' not in text else .6} for text in texts]


class NlpTests(unittest.TestCase):
    def test_aspects_are_separated_and_source_offsets_match(self):
        text='画面很好，但是优化太差。'
        items,_=candidates(text)
        self.assertEqual([i['aspect'] for i in items],['visual','performance'])
        for item in items: self.assertEqual(text[item['start']:item['end']],item['evidence'])

    def test_abstain_questions_hypothetical_facts_and_multi_aspect(self):
        for text in ['剧情很好吗？','如果优化很好就买','剧情已经打完了','画面和剧情都很好']:
            with self.subTest(text=text): self.assertFalse(candidates(text)[0])

    def test_labels_independent_mixed_once_and_missing_is_null(self):
        rows=[{'recommendationid':'1','voted_up':False,'text':'画面很好，但是画面太差。'},
              {'recommendationid':'2','voted_up':False,'text':'剧情很好，剧情很好。'}]
        summary,_=aspect_analysis(rows,Predictor())
        axes={a['aspect']:a for a in summary['axes']}
        self.assertEqual(axes['visual']['mixed'],1)
        self.assertIsNone(axes['visual']['positive_share'])
        self.assertEqual(axes['story']['positive'],1)
        self.assertIsNone(axes['story']['radar_share'])
        self.assertIsNone(axes['online']['positive_share'])

    def test_topics_separate_labels_and_insufficient_sample(self):
        rows=[{'recommendationid':str(i),'voted_up':True,'text':'背景音乐旋律优美配乐动听，角色故事丰富感人。'+str(i)} for i in range(30)]
        rows += [{'recommendationid':str(100+i),'voted_up':False,'text':'服务器经常掉线，网络连接失败，延迟非常严重。'+str(i)} for i in range(30)]
        # Two valid clusters of vocabulary are supplied so max_df does not remove everything.
        for i in range(10): rows[i]['text']='探索地图充满隐藏宝箱，开放世界拥有自由度。'+str(i)
        positive=topic_analysis(rows,True)
        self.assertEqual(positive['eligible_reviews'],30)
        self.assertEqual(positive['state'],'complete')
        for topic in positive['topics']:
            self.assertTrue(all(int(e['recommendationid'])<100 for e in topic['examples']))
        self.assertEqual(topic_analysis(rows[:5],True)['state'],'insufficient')


if __name__=='__main__': unittest.main()
