# বাংলা মন্তব্য: পাবলিক রিপোর unified-pipeline.yml-এ `ref: \${{...}}`-এর অপ্রয়োজনীয় ব্যাকস্ল্যাশ
# দিয়ে checkout "ref: \main" পাচ্ছিল → invalid refspec → public CI পুরো লাল। রুট-কারণ ফিক্স।
import io

src = 'public-unified-raw.yml'
b = io.open(src, 'rb').read()

count = b.count(b'\\${{')
print('escaped-expressions found:', count)
fixed = b.replace(b'\\${{', b'${{')
io.open('public-unified-fixed.yml', 'wb').write(fixed)

import yaml
d = yaml.safe_load(io.open('public-unified-fixed.yml', encoding='utf-8'))
print('YAML OK, jobs:', list(d['jobs'].keys()))

# যাচাই: checkout ref এখন পরিষ্কার `${{ ... }}`
i = fixed.find(b'ref:')
print(repr(fixed[i:i+70]))
