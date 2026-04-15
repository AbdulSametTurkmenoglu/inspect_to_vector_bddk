import asyncio
import aiohttp
import json
import re

async def fetch():
    url = 'http://www.mevzuat.gov.tr/Metin.Aspx?MevzuatKod=9.5.16292&MevzuatIliski=0&sourceXmlSearch=opsiyonlardan%20kaynaklanan'
    headers = {
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36'
    }
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers) as resp:
            text = await resp.text()
            print('Status:', resp.status)
            print('Text length:', len(text))
            
            iframe_src = re.findall(r'<iframe[^>]+src=[\"\'](.*?)[\"\']', text, re.I)
            print('iframes:', iframe_src)
            
            # Find base64 pdf inside the text
            pdf_data = re.findall(r'data:image/png;base64,.*?\"', text) # Wait, is it PNGs or PDF?
            if pdf_data:
                print('Found base64 images!', len(pdf_data))
            
            pdf_data2 = re.findall(r'data:application/pdf;base64,(.*?)\"', text)
            if pdf_data2:
                print('Found base64 PDF!', len(pdf_data2[0]))
                
            print('Head preview:', text[:300])

asyncio.run(fetch())
