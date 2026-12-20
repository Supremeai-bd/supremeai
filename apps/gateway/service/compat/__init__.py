"""Domain routers split out of gateway/service/frontend_compat.py (#2079).

বাংলা মন্তব্য: প্রতিটি মডিউলের নিজের ``router`` আছে; ফ্যাসাড
``frontend_compat.router``-এ route object-গুলো **মূল ক্রমে** transplant হয়,
তাই ordered route table (path/method/dependency/endpoint) অপরিবর্তিত থাকে।
"""
