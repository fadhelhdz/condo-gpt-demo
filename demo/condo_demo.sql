-- Hand-written synthetic data for CondoGPT's offline demo.
-- Table and column names follow the original application's schema, reduced to the
-- columns the demo uses and adapted to SQLite. Every value here is invented: the
-- markets, buildings, addresses, coordinates, folio numbers and sales are fictional.

CREATE TABLE core_condomarket (
    id INTEGER PRIMARY KEY,
    name VARCHAR(255) NOT NULL UNIQUE
);

CREATE TABLE core_condobuilding (
    id INTEGER PRIMARY KEY,
    address VARCHAR(255) NOT NULL UNIQUE,
    alt_name VARCHAR(255),
    year_built INTEGER,
    floors INTEGER,
    units INTEGER,
    lat DOUBLE PRECISION,
    lon DOUBLE PRECISION,
    market_id INTEGER REFERENCES core_condomarket (id),
    approved BOOLEAN NOT NULL
);

CREATE TABLE core_condounit (
    id INTEGER PRIMARY KEY,
    folio_id VARCHAR(23) NOT NULL UNIQUE,
    unit_no VARCHAR(10),
    beds INTEGER,
    full_baths INTEGER,
    half_baths INTEGER,
    sf INTEGER,
    blacklist BOOLEAN NOT NULL,
    building_id INTEGER REFERENCES core_condobuilding (id),
    penthouse BOOLEAN NOT NULL
);

CREATE TABLE core_condosale (
    id VARCHAR(255) PRIMARY KEY,
    sale_price INTEGER,
    closing_date DATE,
    condo_unit_id INTEGER NOT NULL REFERENCES core_condounit (id),
    blacklist BOOLEAN NOT NULL,
    qualification_description VARCHAR(255),
    "order" INTEGER NOT NULL
);

INSERT INTO core_condomarket (id, name) VALUES
    (1, 'Harbor Point'),
    (2, 'Cedar Flats');

-- Demo Lofts is not approved, so the app's rules exclude it.
INSERT INTO core_condobuilding (id, address, alt_name, year_built, floors, units, lat, lon, market_id, approved) VALUES
    (1, '100 Example Avenue', 'Example Tower', 2015, 30, 4, 10.1001, -20.2001, 1, 1),
    (2, '200 Sample Street', 'Sample Residences', 2008, 12, 3, 10.1102, -20.2103, 1, 1),
    (3, '300 Demo Drive', 'Demo Lofts', 1999, 6, 2, 10.1203, -20.2204, 2, 0);

INSERT INTO core_condounit (id, folio_id, unit_no, beds, full_baths, half_baths, sf, blacklist, building_id, penthouse) VALUES
    (1, 'DEMO-0001', '101', 1, 1, 0, 720, 0, 1, 0),
    (2, 'DEMO-0002', '102', 2, 2, 0, 1050, 0, 1, 0),
    (3, 'DEMO-0003', '201', 2, 2, 1, 1120, 0, 1, 0),
    (4, 'DEMO-0004', 'PH1', 3, 3, 1, 2400, 0, 1, 1),
    (5, 'DEMO-0005', '1A', 2, 2, 0, 980, 0, 2, 0),
    (6, 'DEMO-0006', '2B', 1, 1, 0, 650, 0, 2, 0),
    (7, 'DEMO-0007', '3C', 3, 2, 1, 1500, 0, 2, 0),
    (8, 'DEMO-0008', '1', 2, 1, 0, 900, 0, 3, 0),
    (9, 'DEMO-0009', '2', 1, 1, 0, 610, 0, 3, 0);

-- Sale DEMO-S06 is blacklisted and DEMO-S11 is in an unapproved building, so the
-- demo answers must ignore them even though they are the latest sales.
INSERT INTO core_condosale (id, sale_price, closing_date, condo_unit_id, blacklist, qualification_description, "order") VALUES
    ('DEMO-S01', 410000, '2019-02-10', 1, 0, 'Synthetic sale', 0),
    ('DEMO-S02', 520000, '2022-06-30', 1, 0, 'Synthetic sale', 0),
    ('DEMO-S03', 640000, '2020-09-15', 2, 0, 'Synthetic sale', 0),
    ('DEMO-S04', 700000, '2021-11-01', 3, 0, 'Synthetic sale', 0),
    ('DEMO-S05', 2450000, '2024-03-15', 4, 0, 'Synthetic sale', 0),
    ('DEMO-S06', 9999999, '2024-05-01', 4, 1, 'Synthetic sale', 0),
    ('DEMO-S07', 380000, '2018-04-20', 5, 0, 'Synthetic sale', 0),
    ('DEMO-S08', 455000, '2023-08-08', 5, 0, 'Synthetic sale', 0),
    ('DEMO-S09', 300000, '2021-01-25', 6, 0, 'Synthetic sale', 0),
    ('DEMO-S10', 890000, '2023-12-12', 7, 0, 'Synthetic sale', 0),
    ('DEMO-S11', 350000, '2024-06-01', 8, 0, 'Synthetic sale', 0),
    ('DEMO-S12', 210000, '2017-07-07', 9, 0, 'Synthetic sale', 0);
