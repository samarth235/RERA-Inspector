-- =====================================================================
-- RERA Inspector : reference / master data
-- =====================================================================
SET search_path TO rera, public;

INSERT INTO approval_type (name, issuing_authority, is_mandatory) VALUES
 ('Land Conversion Order',        'Revenue Department / Deputy Commissioner', TRUE),
 ('Building Plan Sanction',       'Local Planning Authority (BBMP / BDA / PMC / GHMC)', TRUE),
 ('Commencement Certificate',     'Local Planning Authority', TRUE),
 ('Environmental Clearance',      'State Environment Impact Assessment Authority (SEIAA)', TRUE),
 ('Fire NOC',                     'State Fire and Emergency Services', TRUE),
 ('Airport Height Clearance',     'Airports Authority of India', FALSE),
 ('Water and Sewerage Sanction',  'Water Supply and Sewerage Board', FALSE),
 ('Electricity Load Sanction',    'State Electricity Distribution Company', FALSE),
 ('Occupancy Certificate',        'Local Planning Authority', FALSE);

INSERT INTO complaint_category (name, severity_weight) VALUES
 ('Possession Delay',               9),
 ('Refund Not Paid',                8),
 ('Construction Quality',           7),
 ('Deviation from Sanctioned Plan', 8),
 ('Amenities Not Provided',         5),
 ('Title or Land Dispute',         10),
 ('Unfair Payment Demand',          6),
 ('Maintenance and Handover',       4),
 ('Agreement or Documentation',     5),
 ('Other',                          3);

INSERT INTO work_item (name, category) VALUES
 ('Excavation',                'Structure'),
 ('Foundation',                'Structure'),
 ('Superstructure',            'Structure'),
 ('Masonry',                   'Structure'),
 ('Plumbing',                  'Services'),
 ('Electrical',                'Services'),
 ('Lifts',                     'Services'),
 ('Internal Roads',            'Infrastructure'),
 ('Water Supply and STP',      'Infrastructure'),
 ('Clubhouse',                 'Amenities'),
 ('Landscaping',               'Amenities'),
 ('Internal Finishing',        'Finishing');

-- Scoring models: weights are data, so they can be tuned and versioned
INSERT INTO score_model (version, description, is_active) VALUES
 ('v0.9', 'Equal weights baseline', FALSE),
 ('v1.0', 'Homebuyer-focused weights: delivery delay and complaints weighted highest', TRUE);

INSERT INTO score_weight (model_id, component, weight)
SELECT m.model_id, w.component, w.weight
FROM score_model m
JOIN (VALUES
   ('v0.9','approval',0.200),('v0.9','delay',0.200),('v0.9','sales',0.200),
   ('v0.9','complaint',0.200),('v0.9','builder',0.200),
   ('v1.0','approval',0.200),('v1.0','delay',0.300),('v1.0','sales',0.150),
   ('v1.0','complaint',0.200),('v1.0','builder',0.150)
) AS w(version, component, weight) ON w.version = m.version;

INSERT INTO app_user (name, email, role) VALUES
 ('Demo Buyer',    'buyer@example.com',    'buyer'),
 ('Demo Analyst',  'analyst@example.com',  'analyst'),
 ('Demo Reviewer', 'reviewer@example.com', 'reviewer');
