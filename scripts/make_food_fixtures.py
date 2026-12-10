"""Regenerate the SYNTHETIC demo food catalog and price CSV in data/fixtures/.

All values are made up for local development and demos: approximate nutrition, invented
products and prices, and draft recipes that a person must review before approval.
Run: python3 scripts/make_food_fixtures.py
"""
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "data" / "fixtures"
import json, csv
N = ["energy_kcal","protein_g","carbs_g","fat_g","fiber_g","sodium_mg","calcium_mg","iron_mg","potassium_mg","vitamin_c_mg"]
# key, name, values (10 nutrients), vitamin_d or None, diet_tags, requires_cert
G = [
 ("rice_white_dry","White rice (dry)",[365,7.1,80,0.7,1.3,5,28,0.8,115,0],None,["vegan"],[]),
 ("pasta_dry","Pasta (dry)",[371,13,75,1.5,3.2,6,21,1.3,223,0],None,["vegan"],[]),
 ("oats_rolled","Rolled oats",[379,13.2,67.7,6.5,10.1,6,52,4.3,362,0],None,["vegan"],[]),
 ("bread_wheat","Whole wheat bread",[266,10.7,47.5,3.4,6,450,150,3.6,250,0],None,["vegan"],[]),
 ("tortilla_flour","Flour tortillas",[304,8.2,50,7.5,3.5,600,140,3.5,140,0],None,["vegan"],[]),
 ("eggs","Eggs",[143,12.6,0.7,9.5,0,142,56,1.75,138,0],2.0,["vegetarian"],[]),
 ("milk_2pct","Milk, 2%",[50,3.3,4.8,2.0,0,44,120,0.03,140,0.2],1.1,["vegetarian"],["kosher"]),
 ("yogurt_plain","Plain yogurt",[61,3.5,4.7,3.3,0,46,121,0.05,155,0.5],None,["vegetarian"],["kosher"]),
 ("cheese_cheddar","Cheddar cheese",[403,23,3.1,33,0,650,710,0.1,76,0],None,["vegetarian"],["halal","kosher"]),
 ("chicken_breast_raw","Chicken breast (raw)",[120,22.5,0,2.6,0,45,5,0.4,334,0],None,[],["halal","kosher"]),
 ("chicken_thigh_raw","Chicken thighs (raw)",[177,19.7,0,10.9,0,84,9,0.8,242,0],None,[],["halal","kosher"]),
 ("ground_beef_raw","Ground beef 80/20 (raw)",[254,17.2,0,20,0,66,18,1.9,270,0],None,[],["halal","kosher"]),
 ("tuna_canned","Canned tuna in water (drained)",[116,25.5,0,0.8,0,247,11,1.5,237,0],None,[],["kosher"]),
 ("tofu_firm","Firm tofu",[144,17.3,2.8,8.7,2.3,14,683,2.7,237,0.2],None,["vegan"],[]),
 ("black_beans_canned","Black beans (canned, drained)",[91,6,16.6,0.3,6.9,200,35,1.9,300,0],None,["vegan"],[]),
 ("chickpeas_canned","Chickpeas (canned, drained)",[139,7,22.5,2.6,6.4,240,43,1.3,180,0.5],None,["vegan"],[]),
 ("lentils_dry","Lentils (dry)",[352,24.6,63,1.1,10.7,6,35,6.5,677,4.5],None,["vegan"],[]),
 ("peanut_butter","Peanut butter",[588,25,20,50,6,430,49,1.9,649,0],None,["vegan"],[]),
 ("potatoes","Potatoes",[77,2,17.5,0.1,2.2,6,12,0.8,425,19.7],None,["vegan"],[]),
 ("onions","Onions",[40,1.1,9.3,0.1,1.7,4,23,0.2,146,7.4],None,["vegan"],[]),
 ("carrots","Carrots",[41,0.9,9.6,0.2,2.8,69,33,0.3,320,5.9],None,["vegan"],[]),
 ("broccoli_frozen","Frozen broccoli",[28,3,5,0.3,3,24,50,0.6,250,50],None,["vegan"],[]),
 ("spinach","Fresh spinach",[23,2.9,3.6,0.4,2.2,79,99,2.7,558,28],None,["vegan"],[]),
 ("bell_pepper","Bell pepper",[26,1,6,0.3,2.1,4,7,0.4,211,128],None,["vegan"],[]),
 ("tomatoes_canned","Canned diced tomatoes",[32,1.6,7,0.3,1.9,140,34,1.3,191,12.6],None,["vegan"],[]),
 ("bananas","Bananas",[89,1.1,22.8,0.3,2.6,1,5,0.3,358,8.7],None,["vegan"],[]),
 ("apples","Apples",[52,0.3,13.8,0.2,2.4,1,6,0.1,107,4.6],None,["vegan"],[]),
 ("mixed_veg_frozen","Frozen mixed vegetables",[72,3.3,13.5,0.5,4,47,25,0.9,212,9],None,["vegan"],[]),
 ("vegetable_oil","Vegetable oil",[884,0,0,100,0,0,0,0,0,0],0.0,["vegan"],[]),
 ("salsa","Salsa",[36,1.5,7,0.2,1.8,711,30,0.4,275,4],None,["vegan"],[]),
 ("soy_sauce","Soy sauce",[53,8.1,4.9,0.6,0.8,5493,33,1.5,435,0],None,["vegan"],[]),
]
groups=[]
for key,name,vals,vd,tags,cert in G:
    nut=dict(zip(N,vals))
    if vd is not None: nut["vitamin_d_mcg"]=vd
    groups.append({"key":key,"name":name,"preparation_state":"raw","nutrients_per_100g":nut,"diet_tags":tags,"requires_certification_for":cert})

R = [
 ("oats_banana_pb","Peanut butter banana oatmeal",["breakfast"],["american"],10,["microwave"],[("oats_rolled",80),("milk_2pct",240),("bananas",100),("peanut_butter",16)],
  ["Microwave oats with milk for 2 to 3 minutes, stirring halfway.","Top with sliced banana and peanut butter."],"Eat right away."),
 ("scrambled_eggs_toast","Scrambled eggs with spinach and toast",["breakfast"],["american"],10,["stove"],[("eggs",150),("bread_wheat",70),("vegetable_oil",5),("spinach",30)],
  ["Wilt spinach in oil over medium heat.","Add beaten eggs and stir until fully set, with no runny egg.","Serve with toast."],"Cook eggs until firm. Eat right away."),
 ("yogurt_oats_apple","Yogurt bowl with oats and apple",["breakfast"],["american"],5,[],[("yogurt_plain",200),("oats_rolled",50),("apples",120)],
  ["Chop the apple.","Layer yogurt, oats and apple in a bowl."],"Keep yogurt refrigerated; eat within 2 hours once out."),
 ("pb_banana_toast","Peanut butter banana toast",["breakfast"],["american"],5,[],[("bread_wheat",80),("peanut_butter",32),("bananas",120)],
  ["Toast the bread if you like.","Spread peanut butter and top with sliced banana."],None),
 ("veggie_egg_burrito","Veggie egg breakfast burrito",["breakfast","main"],["mexican"],15,["stove"],[("tortilla_flour",90),("eggs",100),("bell_pepper",60),("salsa",40),("cheese_cheddar",20),("vegetable_oil",5)],
  ["Soften diced pepper in oil.","Add beaten eggs and cook until fully set.","Fill tortillas with eggs, cheese and salsa."],"Refrigerate leftovers within 2 hours; use within 3 days."),
 ("tofu_scramble","Tofu scramble with toast",["breakfast"],["american"],15,["stove"],[("tofu_firm",150),("spinach",40),("onions",40),("vegetable_oil",10),("bread_wheat",60)],
  ["Cook diced onion in oil until soft.","Crumble in tofu and cook 5 minutes.","Stir in spinach until wilted. Serve with toast."],"Refrigerate leftover tofu covered; use within 3 days."),
 ("potato_egg_hash","Potato and egg hash",["breakfast","main"],["american"],25,["stove"],[("potatoes",250),("eggs",100),("onions",50),("vegetable_oil",10)],
  ["Dice potatoes small and fry in oil 12 to 15 minutes until tender.","Add onion and cook 3 minutes.","Push aside, cook eggs until fully set, and mix."],"Refrigerate within 2 hours; use within 3 days."),
 ("banana_oat_pancakes","Banana oat pancakes",["breakfast"],["american"],20,["stove"],[("oats_rolled",70),("eggs",100),("bananas",120),("vegetable_oil",5)],
  ["Mash banana; mix with eggs and oats.","Cook small pancakes in oiled pan 2 to 3 minutes per side until set in the middle."],None),
 ("chicken_rice_broccoli","Chicken, rice and broccoli bowl",["main"],["american","asian"],30,["stove"],[("chicken_breast_raw",150),("rice_white_dry",90),("broccoli_frozen",150),("vegetable_oil",10),("soy_sauce",15)],
  ["Cook rice.","Cook sliced chicken in oil until it reaches 165°F (74°C) inside.","Steam or pan-cook broccoli; toss everything with soy sauce."],"Refrigerate within 2 hours; use within 3 days. Reheat to 165°F."),
 ("chicken_fajita_bowl","Chicken fajita rice bowl",["main"],["mexican"],30,["stove"],[("chicken_breast_raw",140),("rice_white_dry",80),("bell_pepper",100),("onions",60),("salsa",50),("vegetable_oil",10)],
  ["Cook rice.","Cook chicken strips in oil to 165°F (74°C).","Add peppers and onions, cook until soft. Serve over rice with salsa."],"Refrigerate within 2 hours; use within 3 days."),
 ("beef_pasta_tomato","Beef and tomato pasta",["main"],["italian"],25,["stove"],[("ground_beef_raw",100),("pasta_dry",100),("tomatoes_canned",200),("onions",50)],
  ["Boil pasta.","Brown beef with onion until no pink remains (160°F / 71°C).","Add tomatoes, simmer 10 minutes, toss with pasta."],"Refrigerate within 2 hours; use within 3 days."),
 ("beef_tacos","Beef tacos",["main"],["mexican"],20,["stove"],[("ground_beef_raw",100),("tortilla_flour",90),("salsa",50),("cheese_cheddar",20),("bell_pepper",50)],
  ["Brown beef until no pink remains (160°F / 71°C).","Warm tortillas; fill with beef, diced pepper, cheese and salsa."],"Refrigerate filling within 2 hours; use within 3 days."),
 ("tuna_pasta","Tuna and vegetable pasta",["main"],["italian"],20,["stove"],[("tuna_canned",113),("pasta_dry",100),("mixed_veg_frozen",100),("vegetable_oil",10)],
  ["Boil pasta, adding frozen vegetables for the last 4 minutes.","Drain and toss with tuna and oil."],"Refrigerate within 2 hours; use within 2 days."),
 ("tuna_rice_bowl","Tuna rice bowl",["main"],["asian"],20,["stove"],[("tuna_canned",113),("rice_white_dry",80),("carrots",60),("soy_sauce",10),("vegetable_oil",5)],
  ["Cook rice.","Grate carrot.","Top rice with tuna and carrot; dress with soy sauce and oil."],"Refrigerate within 2 hours; use within 2 days."),
 ("lentil_curry","Lentil and spinach curry with rice",["main"],["indian"],40,["stove"],[("lentils_dry",80),("tomatoes_canned",200),("onions",60),("spinach",50),("rice_white_dry",70),("vegetable_oil",10)],
  ["Cook onion in oil until soft.","Add rinsed lentils, tomatoes and 2 cups water; simmer 25 minutes.","Stir in spinach. Serve with rice."],"Refrigerate within 2 hours; use within 4 days."),
 ("black_bean_rice","Black beans and rice",["main"],["mexican"],25,["stove"],[("black_beans_canned",240),("rice_white_dry",80),("salsa",60),("bell_pepper",60),("vegetable_oil",5)],
  ["Cook rice.","Warm beans with diced pepper in oil.","Serve over rice with salsa."],"Refrigerate within 2 hours; use within 4 days."),
 ("chickpea_spinach_stew","Chickpea and spinach stew",["main"],["mediterranean"],25,["stove"],[("chickpeas_canned",250),("tomatoes_canned",200),("spinach",60),("onions",50),("bread_wheat",60),("vegetable_oil",10)],
  ["Cook onion in oil.","Add chickpeas and tomatoes; simmer 15 minutes.","Stir in spinach. Serve with bread."],"Refrigerate within 2 hours; use within 4 days."),
 ("tofu_stir_fry","Tofu vegetable stir-fry",["main"],["asian"],25,["stove"],[("tofu_firm",150),("rice_white_dry",80),("mixed_veg_frozen",150),("soy_sauce",15),("vegetable_oil",10)],
  ["Cook rice.","Fry cubed tofu in oil until golden.","Add vegetables and soy sauce; cook until hot."],"Refrigerate within 2 hours; use within 3 days."),
 ("veggie_pasta_cheese","Broccoli cheddar pasta",["main"],["american"],20,["stove"],[("pasta_dry",100),("broccoli_frozen",150),("cheese_cheddar",30),("vegetable_oil",10),("onions",40)],
  ["Boil pasta with broccoli for the last 4 minutes.","Cook onion in oil; toss with pasta and grated cheese."],"Refrigerate within 2 hours; use within 3 days."),
 ("bean_cheese_quesadilla","Bean and cheese quesadilla",["main"],["mexican"],15,["stove"],[("tortilla_flour",90),("black_beans_canned",150),("cheese_cheddar",40),("salsa",40)],
  ["Fill tortillas with mashed beans and cheese.","Cook in a dry pan 2 to 3 minutes per side. Serve with salsa."],None),
 ("egg_fried_rice","Vegetable egg fried rice",["main"],["asian"],25,["stove"],[("rice_white_dry",90),("eggs",100),("mixed_veg_frozen",100),("soy_sauce",15),("vegetable_oil",10)],
  ["Cook rice (cooled rice works best).","Fry vegetables in oil, add rice, then push aside and scramble eggs until set.","Mix with soy sauce."],"Cool rice quickly and refrigerate within 1 hour; use within 1 day."),
 ("chicken_potato_traybake","Chicken and potato traybake",["main"],["american"],45,["oven"],[("chicken_thigh_raw",180),("potatoes",250),("carrots",100),("vegetable_oil",10)],
  ["Heat oven to 425°F (220°C).","Toss chopped potatoes, carrots and chicken with oil.","Roast 35 to 40 minutes until chicken reaches 165°F (74°C)."],"Refrigerate within 2 hours; use within 3 days."),
 ("potato_lentil_soup","Potato lentil soup with bread",["main"],["american"],40,["stove"],[("lentils_dry",70),("potatoes",200),("carrots",80),("onions",60),("vegetable_oil",10),("bread_wheat",50)],
  ["Cook onion and carrot in oil.","Add lentils, diced potato and 3 cups water; simmer 25 minutes.","Serve with bread."],"Refrigerate within 2 hours; use within 4 days."),
 ("pb_noodles","Peanut noodles with vegetables",["main"],["asian"],20,["stove"],[("pasta_dry",100),("peanut_butter",32),("soy_sauce",15),("carrots",60),("broccoli_frozen",100)],
  ["Boil pasta with broccoli for the last 4 minutes.","Whisk peanut butter, soy sauce and a little hot water.","Toss with pasta and grated carrot."],"Refrigerate within 2 hours; use within 3 days."),
 ("tuna_melt","Tuna melt with spinach",["main"],["american"],15,["stove"],[("bread_wheat",100),("tuna_canned",113),("cheese_cheddar",30),("spinach",30)],
  ["Mix tuna with spinach.","Make sandwiches with cheese and toast in a pan until cheese melts."],None),
 ("chicken_wrap","Chicken and yogurt wrap",["main"],["mediterranean"],20,["stove"],[("tortilla_flour",90),("chicken_breast_raw",120),("spinach",30),("yogurt_plain",50),("bell_pepper",50)],
  ["Cook chicken strips to 165°F (74°C).","Fill tortillas with chicken, spinach, pepper and yogurt."],"Refrigerate cooked chicken within 2 hours; use within 3 days."),
 ("chili_beef_beans","Beef and bean chili with rice",["main"],["american"],35,["stove"],[("ground_beef_raw",100),("black_beans_canned",150),("tomatoes_canned",200),("onions",50),("rice_white_dry",60)],
  ["Brown beef with onion until no pink remains (160°F / 71°C).","Add beans and tomatoes; simmer 20 minutes.","Serve with rice."],"Refrigerate within 2 hours; use within 4 days."),
 ("veggie_chili","Two-bean veggie chili with rice",["main"],["american"],35,["stove"],[("black_beans_canned",200),("chickpeas_canned",150),("tomatoes_canned",200),("bell_pepper",80),("onions",50),("rice_white_dry",60)],
  ["Cook onion and pepper until soft.","Add beans, chickpeas and tomatoes; simmer 20 minutes.","Serve with rice."],"Refrigerate within 2 hours; use within 4 days."),
 ("baked_potato_beans","Loaded potato with beans and cheese",["main"],["american"],15,["microwave"],[("potatoes",350),("black_beans_canned",120),("cheese_cheddar",30),("salsa",40)],
  ["Prick potatoes and microwave 8 to 10 minutes until soft.","Top with warmed beans, cheese and salsa."],None),
 ("spinach_egg_pasta","Spinach and egg pasta",["main"],["italian"],20,["stove"],[("pasta_dry",100),("eggs",100),("spinach",60),("vegetable_oil",10),("cheese_cheddar",20)],
  ["Boil pasta.","Wilt spinach in oil, add beaten eggs and cook until fully set.","Toss with pasta and cheese."],"Refrigerate within 2 hours; use within 2 days."),
]
recipes=[]
nut={g["key"]:g["nutrients_per_100g"] for g in groups}
for key,name,slots,cuis,prep,equip,ings,instr,storage in R:
    kcal=sum(nut[g]["energy_kcal"]*gr/100 for g,gr in ings)
    prot=sum(nut[g]["protein_g"]*gr/100 for g,gr in ings)
    print(f"{key:28s} {kcal:6.0f} kcal {prot:5.1f} g")
    recipes.append({"key":key,"name":name,"allowed_slots":slots,"cuisine_tags":cuis,"prep_minutes":prep,"equipment":equip,
      "ingredients":[{"group":g,"edible_grams":gr} for g,gr in ings],"instructions":instr,"storage_note":storage})
json.dump({"_note":"SYNTHETIC demo catalog. Nutrition values are approximate reference figures for development only and must be replaced by a reviewed USDA FoodData Central import. Recipes are drafts written by Claude Code and are NOT approved; a human reviewer must approve each one (spec 4.4).",
  "ingredient_groups":groups,"recipes":recipes}, open(FIXTURES / "synthetic_utd_food_catalog.json", "w"), indent=1)

# sku, name, brand, group, category, qty, unit, edible_grams, price, observed, availability, dietary_tags, cert_evidence, allergens, shelf, density
P=[
 ("D-RICE-2","Long grain white rice","Demo Basics","rice_white_dry","staples",2,"lb","", "2.49","2026-12-01","in_stock","vegan","","",""," "),
 ("D-RICE-5","Long grain white rice, family size","Demo Basics","rice_white_dry","staples",5,"lb","","5.49","2026-12-01","in_stock","vegan","","","",""),
 ("D-PASTA-16","Spaghetti","Demo Basics","pasta_dry","staples",16,"oz","","1.29","2026-12-01","in_stock","vegan","","wheat","",""),
 ("D-OATS-42","Old fashioned oats","Demo Basics","oats_rolled","staples",42,"oz","","4.79","2026-12-01","in_stock","vegan","","","",""),
 ("D-BREAD-20","Whole wheat bread","Demo Bakery","bread_wheat","fresh",20,"oz","","2.49","2026-12-01","in_stock","vegan","","wheat","7",""),
 ("D-TORT-10","Flour tortillas, 10 count","Demo Basics","tortilla_flour","staples",10,"ct","450","2.99","2026-12-01","in_stock","vegan","","wheat","14",""),
 ("D-EGGS-12","Large eggs, 12 count","Demo Farms","eggs","fresh",12,"ct","600","3.29","2026-12-01","in_stock","vegetarian","","egg","21",""),
 ("D-MILK-GAL","2% milk","Demo Dairy","milk_2pct","fresh",1,"gal","","3.79","2026-12-01","in_stock","vegetarian","","milk","7","1.03"),
 ("D-YOG-32","Plain yogurt","Demo Dairy","yogurt_plain","fresh",32,"oz","","3.49","2026-12-01","in_stock","vegetarian","","milk","14",""),
 ("D-CHED-8","Cheddar cheese block","Demo Dairy","cheese_cheddar","fresh",8,"oz","","2.99","2026-12-01","in_stock","vegetarian","","milk","21",""),
 ("D-CHKB-40","Chicken breast, value pack","Demo Meats","chicken_breast_raw","protein",2.5,"lb","","9.99","2026-12-01","in_stock","","","","2",""),
 ("D-CHKB-H16","Halal chicken breast","Demo Halal (synthetic)","chicken_breast_raw","protein",1,"lb","","5.49","2026-12-01","in_stock","halal","SYNTHETIC demo certificate for testing only","","2",""),
 ("D-CHKT-3","Chicken thighs","Demo Meats","chicken_thigh_raw","protein",3,"lb","","7.49","2026-12-01","in_stock","","","","2",""),
 ("D-BEEF-16","Ground beef 80/20","Demo Meats","ground_beef_raw","protein",1,"lb","","5.49","2026-11-26","in_stock","","","","2",""),
 ("D-TUNA-5","Chunk light tuna in water","Demo Sea","tuna_canned","staples",5,"oz","113","1.19","2026-12-01","in_stock","","","fish","",""),
 ("D-TOFU-14","Firm tofu","Demo Soy","tofu_firm","fresh",14,"oz","","2.29","2026-12-01","in_stock","vegan","","soy","5",""),
 ("D-BBEAN-15","Black beans","Demo Basics","black_beans_canned","staples",15.5,"oz","240","0.99","2026-12-01","in_stock","vegan","","","",""),
 ("D-CHICK-15","Chickpeas","Demo Basics","chickpeas_canned","staples",15.5,"oz","250","1.09","2026-12-01","in_stock","vegan","","","",""),
 ("D-LENT-16","Brown lentils","Demo Basics","lentils_dry","staples",1,"lb","","1.79","2026-12-01","in_stock","vegan","","","",""),
 ("D-PB-16","Creamy peanut butter","Demo Basics","peanut_butter","staples",16,"oz","","2.79","2026-12-01","in_stock","vegan","","peanut","",""),
 ("D-POT-5","Russet potatoes","Demo Produce","potatoes","fresh",5,"lb","","4.49","2026-12-01","in_stock","vegan","","","",""),
 ("D-ONION-3","Yellow onions","Demo Produce","onions","fresh",3,"lb","","3.29","2026-12-01","in_stock","vegan","","","",""),
 ("D-CARROT-2","Carrots","Demo Produce","carrots","fresh",2,"lb","","1.99","2026-12-01","in_stock","vegan","","","",""),
 ("D-BROC-12","Frozen broccoli florets","Demo Frozen","broccoli_frozen","staples",12,"oz","","1.79","2026-12-01","in_stock","vegan","","","",""),
 ("D-SPIN-10","Fresh spinach","Demo Produce","spinach","fresh",10,"oz","","2.49","2026-11-22","in_stock","vegan","","","5",""),
 ("D-PEPPER-1","Green bell pepper","Demo Produce","bell_pepper","fresh",1,"ct","150","0.99","2026-12-01","in_stock","vegan","","","7",""),
 ("D-TOM-14","Diced tomatoes","Demo Basics","tomatoes_canned","staples",14.5,"oz","","1.19","2026-12-01","in_stock","vegan","","","",""),
 ("D-BAN-2","Bananas, about 2 lb","Demo Produce","bananas","fresh",2,"lb","","1.29","2026-12-01","in_stock","vegan","","","5",""),
 ("D-APPLE-3","Gala apples","Demo Produce","apples","fresh",3,"lb","","4.49","2026-12-01","in_stock","vegan","","","",""),
 ("D-MIXV-12","Frozen mixed vegetables","Demo Frozen","mixed_veg_frozen","staples",12,"oz","","1.49","2026-12-01","in_stock","vegan","","","",""),
 ("D-OIL-48","Vegetable oil","Demo Basics","vegetable_oil","staples",48,"fl_oz","","4.99","2026-12-01","in_stock","vegan","","","","0.92"),
 ("D-SALSA-16","Medium salsa","Demo Basics","salsa","staples",16,"oz","","2.79","2026-12-01","in_stock","vegan","","","",""),
 ("D-SALSA-X","Salsa, value brand (allergen info missing)","Demo Value","salsa","staples",16,"oz","","1.99","2026-12-01","in_stock","vegan","","UNKNOWN","",""),
 ("D-SOY-10","Soy sauce","Demo Basics","soy_sauce","staples",10,"fl_oz","","2.49","2026-12-01","in_stock","vegan","","soy;wheat","","1.17"),
]
with open(FIXTURES / "synthetic_utd_prices.csv", "w", newline="") as fh:
    w=csv.writer(fh)
    w.writerow(["sku","store_id","product_name","brand","category","package_quantity","package_unit","edible_grams","price_cents","currency","observed_at","availability","source_url","source_kind","dietary_tags","certification_evidence","allergen_tags","nutrition_ref","ingredient_group","shelf_life_days","density_g_per_ml"])
    for (sku,name,brand,grp,cat,q,u,eg,price,obs,av,tags,cert,alg,shelf,dens) in P:
        cents=int(round(float(price)*100))
        alg = "none" if alg == "" else ("" if alg == "UNKNOWN" else alg)
        w.writerow([sku,"demo-store-1",name,brand,cat,q,u,eg,cents,"USD",obs,av,"","fixture",tags,cert,alg,grp,grp,shelf,dens.strip()])
