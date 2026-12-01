# Lucas Matt AI Agent - Setup (Roman Urdu)

Ye system leads dhoondta hai, WhatsApp numbers nikalta hai, aur har lead ke liye email ka message likhta hai.
**Ye khud email ya WhatsApp message nahi bhejta.** Aap message dashboard se copy karke khud bhejte hain.

## Laptop par chalana (VS Code)
1. Terminal: `pip install -r requirements.txt`
2. `.env.example` ki copy banakar `.env` rakhein aur ADMIN_USER, ADMIN_PASS, SECRET_KEY bharein.
3. (Achi alag alag emails ke liye) aistudio.google.com se free Gemini key lekar GEMINI_API_KEY mein likhein.
4. `python app.py` chalayein, Chrome mein http://localhost:5000 kholein.

## Dashboard
- Business type + city likhein, "Start job" dabayein.
- Table mein email, phone, WhatsApp ("Open +number" par click se chat khulti hai), website aur social links aate hain.
- "View message" se likhi hui email dikhti hai; "Copy message" / "Copy subject" / "Copy email" se copy karein.
- Jis lead ko aap contact kar chuke hon use "Mark done" kar dein.
- Data `leads.db` mein save hota hai. Jo business, email ya number pehle se saved ho wo dobara nahi nikalta.

## Zaroori baatein
- "from phone number (may not use WhatsApp)" ka matlab hai ke ye number phone ka hai, pata nahi WhatsApp par hai ya nahi.
  "found on website" wala number business ne khud WhatsApp ke liye diya hota hai.
- Cold email ke qawaneen (jaise US ka CAN-SPAM) lagu hote hain: sachi offer likhein, address dein, aur jo "no" kahe usay dobara contact na karein.
- Free hosting (Render) par `leads.db` restart par mit sakti hai, isliye "Download CSV" karte rahein.
