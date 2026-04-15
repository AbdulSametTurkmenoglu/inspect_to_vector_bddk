import json
import base64
import re

file_path = r'c:\Users\samet\Desktop\bbdk\bddk_mevzuat_icerik\mevzuat_bankacilik_kanununa_iliskin_duzenlemeler\6456cbaa-d3e9-46ca-90ff-d0a804e5fc9c.json'
with open(file_path, 'r', encoding='utf-8') as f:
    data = json.load(f)

b64 = data.get('base64_content', '')
html_bytes = base64.b64decode(b64)
html_str = html_bytes.decode('utf-8', errors='ignore')

# Check if there is actual page text in the HTML
print('Searching for base64 images:')
images = re.findall(r'data:image/png;base64,(.*?)\"', html_str)
print('Found png count:', len(images))

print('\nSearching for text blocks:')
# remove head and style/scripts
body = re.search(r'<body.*?>.*?</body>', html_str, re.I | re.DOTALL)
if body:
    body_text = body.group(0)
    body_text = re.sub(r'<script.*?>.*?</script>', '', body_text, flags=re.I|re.DOTALL)
    body_text = re.sub(r'<style.*?>.*?</style>', '', body_text, flags=re.I|re.DOTALL)
    body_text = re.sub(r'<[^>]+>', ' ', body_text)
    body_text = re.sub(r'\s+', ' ', body_text).strip()
    print('Body text length:', len(body_text))
    print('Preview:', body_text[:1000])
else:
    print('No body tag found')
