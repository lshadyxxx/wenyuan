CREATE TABLE reorders (
    reorder_id TEXT PRIMARY KEY, marque TEXT, sku TEXT, name TEXT, platforms TEXT,
    state INTEGER, quantity INTEGER, suggested_quantity INTEGER, supplier_id TEXT,
    supplier_name TEXT, sales_reason TEXT, control_remark TEXT
);
INSERT INTO reorders VALUES
    ('RO-2601','SOFA-M3','SOFA-M3-GRY','三人位布艺沙发（灰）','Amazon,Wayfair',8,450,400,'F101','演示家具一厂','',''),
    ('RO-2602','SOFA-M3','SOFA-M3-BEI','三人位布艺沙发（米）','Amazon',8,1200,NULL,'F101','演示家具一厂','',''),
    ('RO-2603','STOOL-F2','STOOL-F2-WHT','折叠收纳凳','Amazon,Temu',8,800,480,'F203','演示五金二厂','',''),
    ('RO-2604','SHELF-B5','SHELF-B5-OAK','五层置物架','Amazon',8,200,160,'F305','演示木业三厂','',''),
    ('RO-2605','DESK-L1','DESK-L1-BLK','升降书桌','Amazon',8,300,260,'F101','演示家具一厂','',''),
    ('RO-2606','SOFA-M3','SOFA-M3-GRY','三人位布艺沙发（灰）','Amazon,Wayfair',3,300,300,'F101','演示家具一厂','','');

CREATE TABLE stock_turnover (
    sku TEXT PRIMARY KEY, stock INTEGER, in_transit INTEGER, undelivered INTEGER,
    avg_sale_7d TEXT, avg_sale_30d TEXT
);
INSERT INTO stock_turnover VALUES
    ('SOFA-M3-GRY',320,400,0,'12.4','10.8'),
    ('SOFA-M3-BEI',150,0,200,'6.0','7.5'),
    ('STOOL-F2-WHT',200,0,0,'9.0','8.2'),
    ('SHELF-B5-OAK',90,60,0,'3.2','4.0'),
    ('DESK-L1-BLK',40,0,0,'2.1','2.5');

CREATE TABLE replenish_params (
    sku TEXT PRIMARY KEY, order_days INTEGER, pickup_days INTEGER, safety_days INTEGER, target_coverage_days INTEGER
);
INSERT INTO replenish_params VALUES
    ('SOFA-M3-GRY',35,7,14,90), ('SOFA-M3-BEI',35,7,14,90), ('STOOL-F2-WHT',30,7,10,75),
    ('SHELF-B5-OAK',30,7,10,75), ('DESK-L1-BLK',30,7,10,75);

CREATE TABLE quotes (
    reorder_id TEXT PRIMARY KEY, supplier_id TEXT, supplier_name TEXT, unit_price TEXT, currency TEXT,
    delivery_days INTEGER, moq INTEGER, box_quantity INTEGER, box_length_cm INTEGER,
    box_width_cm INTEGER, box_height_cm INTEGER, quote_state TEXT
);
INSERT INTO quotes VALUES
    ('RO-2601','F101','演示家具一厂','980.00','CNY',30,50,1,210,90,75,'submitted'),
    ('RO-2602','F101','演示家具一厂','1010.00','CNY',30,50,1,210,90,75,'submitted'),
    ('RO-2603','F203','演示五金二厂','118.00','CNY',25,200,4,60,55,45,'submitted'),
    ('RO-2604','F305','演示木业三厂','365.00','CNY',28,100,1,120,60,12,'submitted');

CREATE TABLE accounting (
    reorder_id TEXT, platform TEXT, estimation_price TEXT, currency TEXT, gross_profit_delivered TEXT,
    gross_profit_pickup TEXT, refund_ratio TEXT, ad_ratio TEXT, PRIMARY KEY (reorder_id, platform)
);
INSERT INTO accounting VALUES
    ('RO-2601','Amazon','459.99','USD','62.30','88.10','0.031','0.082'),
    ('RO-2601','Wayfair','429.00','USD','40.10','71.50','0.024','0.050'),
    ('RO-2602','Amazon','469.99','USD','58.00','80.40','0.031','0.082'),
    ('RO-2603','Amazon','79.99','USD','6.20','9.40','0.045','0.110'),
    ('RO-2603','Temu','15.99','USD','-9.30','-1.85','0.060','0.000'),
    ('RO-2604','Amazon','149.99','USD','21.60','30.20','0.028','0.075'),
    ('RO-2605','Amazon','299.99','USD','45.00','60.00','0.030','0.080');

CREATE TABLE fx (from_currency TEXT, to_currency TEXT, fx_rate TEXT, PRIMARY KEY (from_currency, to_currency));
INSERT INTO fx VALUES ('USD','CNY','7.20');

CREATE TABLE batches (sku TEXT, batch_no INTEGER, PRIMARY KEY (sku, batch_no));
INSERT INTO batches VALUES
    ('SOFA-M3-GRY',2), ('SOFA-M3-GRY',3), ('STOOL-F2-WHT',2),
    ('SHELF-B5-OAK',2), ('SHELF-B5-OAK',3), ('SHELF-B5-OAK',4);
