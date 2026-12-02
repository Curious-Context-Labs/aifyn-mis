import asyncio, edge_tts, subprocess, json, os
S = [  # (file, voice, text spoken, what the question means)
 ("en_cash", "en-IN-NeerjaNeural", "What is the cash and bank balance?"),
 ("en_owes", "en-IN-PrabhatNeural", "Who owes us the most?"),
 ("en_topsupp", "en-US-JennyNeural", "Top five suppliers this year."),
 ("en_sales_oct", "en-IN-NeerjaNeural", "Sales in October."),
 ("en_ratio", "en-GB-RyanNeural", "What is our current ratio?"),
 ("en_forecast", "en-IN-PrabhatNeural", "Cash forecast for the next eight weeks."),
 ("en_profit", "en-US-GuyNeural", "What is our profit this year?"),
 ("en_expenses", "en-IN-NeerjaNeural", "How much did we spend on freight in October?"),
 ("hi_cash_alpha", "hi-IN-SwaraNeural", "अल्फा का कैश कितना है?"),
 ("hi_topsupp_month", "hi-IN-MadhurNeural", "टॉप फाइव सप्लायर्स इस महीने"),
 ("hi_kharcha", "hi-IN-SwaraNeural", "पिछले महीने का खर्चा कितना था?"),
 ("hi_owes", "hi-IN-MadhurNeural", "सबसे ज़्यादा पैसा किसने देना है?"),
 ("hien_cash_alpha", "en-IN-NeerjaNeural", "Alpha ka cash kitna hai?"),
 ("hien_topsupp", "en-IN-PrabhatNeural", "Top 5 suppliers is mahine."),
 # held out: not tuned against (the prompt was chosen before these were made)
 ("en_owe_gamma", "en-IN-PrabhatNeural", "How much do we owe Gamma Industries?"),
 ("en_iscr", "en-US-JennyNeural", "What is the interest coverage ratio?"),
 ("hi_sales_oct", "hi-IN-SwaraNeural", "अक्टूबर में कितनी सेल्स हुई?"),
 ("hi_profit", "hi-IN-MadhurNeural", "इस साल का प्रॉफिट कितना है?"),
 ("hien_kharcha", "en-IN-NeerjaNeural", "Pichle mahine ka kharcha kitna tha?"),
]
async def main():
    for f, v, t in S:
        await edge_tts.Communicate(t, v).save(f + ".mp3")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", f + ".mp3", "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "32k", f + ".ogg"], check=True)
        os.remove(f + ".mp3")
    json.dump([{"file": f + ".ogg", "voice": v, "text": t} for f, v, t in S], open("index.json", "w"), ensure_ascii=False, indent=1)
asyncio.run(main())
