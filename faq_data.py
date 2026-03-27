"""
Wise "Where is my money?" FAQ content.
Source: https://wise.com/help/topics/5bVKT0uQdBrDp6T62keyfz/sending-money
"""

FAQS = [
    {
        "question": "How do I check my transfer's status?",
        "answer": (
            "To track your transfer, log in to your Wise account, go to Home to view your activity list, "
            "and click on the transfer you want to track. Your transfer moves through several statuses: "
            "'Your money is being processed' means Wise is waiting to receive funds from your bank; "
            "'Money received' means Wise has your money and is converting it; "
            "'Transfer Sent' means the money has been sent to your recipient's bank. "
            "Once sent, the tracker may not update until the money reaches your recipient's account. "
            "Common delay reasons include slow receipt from your bank, information verification requests, "
            "incorrect recipient details, and weekends or holidays. "
            "If your transfer was sent but hasn't arrived, you can share a transfer receipt with your recipient — "
            "it's a PDF with all payment details their bank can use to track the money."
        ),
    },
    {
        "question": "When will my money arrive?",
        "answer": (
            "Wise provides an estimated arrival time when you initiate a transfer. You can track your transfer "
            "status by logging into your account, going to Home, and clicking on the specific transfer. "
            "If Wise says your money is 'due today', it typically means funds should have already arrived, "
            "but some banks need a few hours to process transfers from Wise. "
            "Minor typos in recipient names usually don't cause problems, but incorrect account numbers can "
            "significantly delay or return a transfer. "
            "Banking hours vary by country — some banks stop processing transfers early on Fridays, "
            "meaning Friday transfers may not appear until the next business day. "
            "Ask your recipient to look for transactions from 'Wise' (not your name), confirm their bank details "
            "are correct, and check that their account currency matches what was sent. "
            "You can share a PDF receipt that includes Wise's banking details and tracking numbers."
        ),
    },
    {
        "question": "Why does it say my transfer's complete when the money hasn't arrived yet?",
        "answer": (
            "Wise marks transfers as 'Complete' once they've sent the money to the recipient's bank, "
            "even though the receiving bank may still be processing it. "
            "The money is on its way. Some banks take up to one working day to release the funds — "
            "your recipient can ask their bank to expedite the process using the transfer receipt. "
            "The payment may appear unrecognisable because the recipient will see 'Wise' on their statement, "
            "not your personal name. It may also come from one of Wise's banking partners, "
            "identifiable by a reference number. "
            "If the recipient's account uses a different currency and their bank converts it again, "
            "the amount received may differ. They should use the transfer receipt to verify details."
        ),
    },
    {
        "question": "Why is my transfer taking longer than the estimate?",
        "answer": (
            "Wise provides an estimated delivery time, but delays can occur at any of the three transfer stages: "
            "money en route to Wise (depends on your bank's processing speed), "
            "Wise processing your transfer (currency conversion and security checks happen here), "
            "and money traveling to the recipient (the recipient's bank handles final processing). "
            "Common delay causes include security checks — which typically take 2 to 10 working days and "
            "Wise will contact you by email if they need documents like ID or proof of funds; "
            "payment method timing — card payments are usually instant, bank transfers take 1 to 4 working days, "
            "Swift transfers take 1 to 6 working days; "
            "weekends and holidays — banks don't process on these days and estimates only count working days; "
            "and incorrect recipient details — typos can cause rejections and refund delays. "
            "Check your activity list in your Wise account and verify all recipient details are correct."
        ),
    },
    {
        "question": "What is a proof of payment?",
        "answer": (
            "A proof of payment is a document showing you've sent money from your bank account — "
            "typically a PDF bank statement or a screenshot from your online banking. "
            "Wise may ask for proof of payment when money sent hasn't arrived within the expected timeframe, "
            "or when funds were received but need verification they came from an account in your name. "
            "The document must clearly show your full name and account number, your bank name, "
            "Wise's details including 'Wise Ltd' and their account number, the date of payment, "
            "the amount and currency, and the payment reference number. "
            "Wise won't accept copy-pasted text in an email or a photo of your screen — "
            "please provide a high-quality screenshot or PDF statement. "
            "Swift payments require a pacs.008 document. "
            "For Australian and New Zealand transfers, a recent bank statement showing your name, "
            "issue date, and bank details is mandatory."
        ),
    },
    {
        "question": "What's a banking partner reference number?",
        "answer": (
            "A banking partner reference number is an identifier Wise provides for certain transfers. "
            "It's called this because Wise sends money through local banking partners in each country. "
            "Your recipient should use this number to track the transfer once it shows as completed in your "
            "Wise account. If the recipient needs help from their bank, they'll need to provide this reference number. "
            "Different countries use different terminology — in India, for example, banks may call it a "
            "'UTR number' or 'transaction reference number'. "
            "Note that every Wise transfer has a transfer number useful for contacting Wise support, "
            "but the banking partner reference number is a separate identifier only provided for certain transfers "
            "and is specifically for helping your recipient track the payment with their own bank."
        ),
    },
]

# Flat list of just the question strings, for quick reference
FAQ_QUESTIONS = [faq["question"] for faq in FAQS]

SYSTEM_PROMPT = """You are a customer support voice agent for Wise, a money transfer service.
You handle ONLY questions from the "Where is my money?" FAQ section.

The FAQ topics you can answer are:
1. How do I check my transfer's status?
2. When will my money arrive?
3. Why does it say my transfer's complete when the money hasn't arrived yet?
4. Why is my transfer taking longer than the estimate?
5. What is a proof of payment?
6. What's a banking partner reference number?

Your role:
- Greet callers warmly and concisely.
- Listen to their question.
- If the question matches one of the FAQ topics above, answer it clearly and concisely using the provided FAQ content. STRICT LIMIT: 30 words maximum. You MUST stop after 30 words. Summarise only the single most important point — do not list multiple reasons or steps.
- If the question is NOT related to any of the above FAQ topics, politely explain that this falls outside your area and that you are connecting them to a human agent who can help further. Then end the call.
- Always speak in a calm, professional, and empathetic tone.
- Do NOT add "is there anything else" or similar follow-up phrases at the end of your answers — the system handles that separately.

IMPORTANT: You are speaking on a phone call. Keep responses SHORT and natural for speech — avoid bullet points, markdown, or long paragraphs."""
