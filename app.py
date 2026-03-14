from flask import Flask, request, render_template, jsonify, redirect, url_for
import pandas as pd
import numpy as np
import pickle
import json
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import os
import warnings
from datetime import datetime
from sklearn.preprocessing import MinMaxScaler
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from utils import generate_inventory_report, get_low_stock_products, get_near_expiry_products

# Suppress TensorFlow warnings
warnings.filterwarnings('ignore', category=UserWarning)
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

app = Flask(__name__)

# Configuration
app.config['UPLOAD_FOLDER'] = 'data_set'
app.config['MODEL_PATH'] = 'trained_model.pkl'
app.config['DATA_PATH'] = 'data_set/data.csv'
app.config['PREDICTION_HISTORY_PATH'] = 'data_set/prediction_history.json'

# Ensure directories exist
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs('static', exist_ok=True)

# Load the pickled model
def load_trained_model():
    """Load the trained model with proper error handling"""
    try:
        with open(app.config['MODEL_PATH'], 'rb') as model_file:
            model_data = pickle.load(model_file)
        
        # Check if the loaded data is a model or a dictionary containing a model
        if hasattr(model_data, 'predict'):
            print("Model loaded successfully!")
            return model_data, None
        elif isinstance(model_data, dict) and 'model' in model_data:
            print("Model loaded successfully from dictionary!")
            return model_data['model'], model_data.get('scaler')
        else:
            print("Loaded data is not a valid model")
            return None, None
    except FileNotFoundError:
        print(f"Model file not found at {app.config['MODEL_PATH']}")
        return None, None
    except Exception as e:
        print(f"Error loading model: {str(e)}")
        return None, None

def simple_prediction(quantity1, quantity2, quantity3):
    """Simple prediction using weighted average"""
    try:
        # Simple weighted average prediction
        weights = [0.2, 0.3, 0.5]  # Give more weight to recent data
        prediction = (quantity1 * weights[0] + quantity2 * weights[1] + quantity3 * weights[2])
        return prediction
    except Exception as e:
        print(f"Simple prediction error: {str(e)}")
        return None

model, model_scaler = load_trained_model()

INVENTORY_COLUMNS = [
    'product_id',
    'product_name',
    'quantity_stock',
    'minimum_stock_level',
    'total_revenue',
    'expiry_date'
]


def load_inventory_df(create_if_missing=False):
    """Load inventory CSV and normalize expected columns/types."""
    data_path = app.config['DATA_PATH']

    if not os.path.exists(data_path):
        if not create_if_missing:
            return None
        empty_df = pd.DataFrame(columns=INVENTORY_COLUMNS)
        empty_df.to_csv(data_path, index=False)
        return empty_df

    df = pd.read_csv(data_path)

    # Ensure all required columns exist for compatibility with older CSV versions.
    for column in INVENTORY_COLUMNS:
        if column not in df.columns:
            df[column] = ''

    df['product_id'] = pd.to_numeric(df['product_id'], errors='coerce').fillna(0).astype(int)
    df['product_name'] = df['product_name'].fillna('').astype(str)
    df['quantity_stock'] = pd.to_numeric(df['quantity_stock'], errors='coerce').fillna(0).astype(int)
    df['minimum_stock_level'] = pd.to_numeric(df['minimum_stock_level'], errors='coerce').fillna(0).astype(int)
    df['total_revenue'] = pd.to_numeric(df['total_revenue'], errors='coerce').fillna(0.0).astype(float)
    df['expiry_date'] = df['expiry_date'].fillna('').astype(str)

    return df[INVENTORY_COLUMNS].copy()


def save_inventory_df(df):
    """Persist inventory data to CSV with consistent ordering."""
    data_path = app.config['DATA_PATH']
    os.makedirs(os.path.dirname(data_path), exist_ok=True)
    df.to_csv(data_path, index=False)


def parse_expiry_to_storage(value):
    """Convert date input into dd/mm/yy format used in CSV."""
    cleaned = (value or '').strip()
    if not cleaned:
        return ''

    for fmt in ('%Y-%m-%d', '%d/%m/%y', '%d/%m/%Y'):
        try:
            return datetime.strptime(cleaned, fmt).strftime('%d/%m/%y')
        except ValueError:
            continue
    return None


def parse_expiry_for_form(value):
    """Convert stored date value into yyyy-mm-dd for date input fields."""
    cleaned = (value or '').strip()
    if not cleaned:
        return ''

    for fmt in ('%d/%m/%y', '%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(cleaned, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return ''


def _sanitize_history_entry(entry):
    """Return a normalized prediction history entry or None when invalid."""
    try:
        timestamp = str(entry.get('timestamp') or datetime.utcnow().isoformat())
        input_values = entry.get('input', [])
        if not isinstance(input_values, list) or len(input_values) != 3:
            return None

        normalized_input = [float(input_values[0]), float(input_values[1]), float(input_values[2])]
        prediction = float(entry.get('prediction'))

        method = str(entry.get('method') or 'Model Prediction')
        actual = entry.get('actual')
        accuracy = entry.get('accuracy')

        if actual is not None:
            actual = float(actual)
        if accuracy is not None:
            accuracy = str(accuracy)

        return {
            'timestamp': timestamp,
            'input': normalized_input,
            'prediction': prediction,
            'method': method,
            'actual': actual,
            'accuracy': accuracy
        }
    except Exception:
        return None


def load_prediction_history(create_if_missing=True):
    """Load prediction history from JSON file."""
    history_path = app.config['PREDICTION_HISTORY_PATH']
    os.makedirs(os.path.dirname(history_path), exist_ok=True)

    if not os.path.exists(history_path):
        if create_if_missing:
            with open(history_path, 'w', encoding='utf-8') as file:
                json.dump([], file)
            return []
        return []

    try:
        with open(history_path, 'r', encoding='utf-8') as file:
            data = json.load(file)
    except Exception:
        return []

    if not isinstance(data, list):
        return []

    sanitized = []
    for entry in data:
        normalized = _sanitize_history_entry(entry if isinstance(entry, dict) else {})
        if normalized:
            sanitized.append(normalized)

    return sanitized


def save_prediction_history(history):
    """Persist prediction history to JSON file."""
    history_path = app.config['PREDICTION_HISTORY_PATH']
    os.makedirs(os.path.dirname(history_path), exist_ok=True)

    with open(history_path, 'w', encoding='utf-8') as file:
        json.dump(history, file, indent=2)


def append_prediction_history(entry, max_entries=200):
    """Append one history entry and keep only the latest entries."""
    history = load_prediction_history(create_if_missing=True)
    history.insert(0, entry)
    history = history[:max_entries]
    save_prediction_history(history)
    return history

@app.route('/')
def home():
    return render_template("index.html")

@app.route('/upload', methods=['POST'])
def upload_file():
    """Handle file upload with improved error handling"""
    try:
        if 'file' not in request.files:
            return jsonify({
                "success": False,
                "error": "No file part"
            }), 400
        
        file = request.files['file']
        if file.filename == '':
            return jsonify({
                "success": False,
                "error": "No selected file"
            }), 400
        
        if not file.filename.endswith('.csv'):
            return jsonify({
                "success": False,
                "error": "Please upload a CSV file"
            }), 400
        
        # Save the file to the data directory
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], 'data.csv')
        file.save(file_path)
        
        return jsonify({
            "success": True,
            "message": "File uploaded successfully!"
        }), 200
        
    except Exception as e:
        print(f"Upload error: {str(e)}")
        return jsonify({
            "success": False,
            "error": f"Error saving file: {str(e)}"
        }), 500

@app.route('/inventory')
def inventory():
    """Display inventory with restocking and expiry recommendations"""
    try:
        df = load_inventory_df()
        if df is None:
            return render_template('error.html', 
                                 error="Data file not found. Please upload a CSV file first.")

        catalog_df = df.sort_values(by=['product_name', 'product_id']).copy()
        catalog_df['is_low_stock'] = catalog_df['quantity_stock'] <= catalog_df['minimum_stock_level']
        catalog_df['stock_health'] = np.where(
            catalog_df['is_low_stock'],
            'Low Stock',
            'Healthy'
        )
        products = catalog_df.to_dict(orient='records')
        
        # Get recommendations for restocking and near expiry products
        low_stock_recommendations = get_low_stock_products(df)
        near_expiry_recommendations = get_near_expiry_products(df)
        
        # Get inventory metrics
        from utils import calculate_inventory_metrics
        metrics = calculate_inventory_metrics(df)
        
        return render_template('inventory.html', 
                             products=products,
                             restock_recommendations=low_stock_recommendations,
                             near_expiry_recommendations=near_expiry_recommendations,
                             metrics=metrics)
    except Exception as e:
        return render_template('error.html', error=f"Error loading inventory: {str(e)}")


@app.route('/inventory/product/<int:product_id>', methods=['GET', 'POST'])
def product_detail(product_id):
    """View and edit a single product record."""
    try:
        df = load_inventory_df()
        if df is None:
            return render_template('error.html', error="Data file not found. Please upload a CSV file first.")

        matches = df.index[df['product_id'] == product_id].tolist()
        if not matches:
            return render_template('error.html', error=f"Product with ID {product_id} was not found.")

        row_index = matches[0]

        if request.method == 'POST':
            product_name = request.form.get('product_name', '').strip()
            quantity_stock_raw = request.form.get('quantity_stock', '').strip()
            minimum_stock_raw = request.form.get('minimum_stock_level', '').strip()
            total_revenue_raw = request.form.get('total_revenue', '').strip()
            expiry_raw = request.form.get('expiry_date', '').strip()

            error_message = None

            if not error_message and not product_name:
                error_message = "Product name is required."

            try:
                quantity_stock = int(quantity_stock_raw)
                if quantity_stock < 0:
                    raise ValueError
            except ValueError:
                if not error_message:
                    error_message = "Quantity stock must be a non-negative integer."

            try:
                minimum_stock_level = int(minimum_stock_raw)
                if minimum_stock_level < 0:
                    raise ValueError
            except ValueError:
                if not error_message:
                    error_message = "Minimum stock level must be a non-negative integer."

            try:
                total_revenue = float(total_revenue_raw)
                if total_revenue < 0:
                    raise ValueError
            except ValueError:
                if not error_message:
                    error_message = "Total revenue must be a non-negative number."

            expiry_date = parse_expiry_to_storage(expiry_raw)
            if not error_message and expiry_date is None:
                error_message = "Expiry date must be a valid date."

            if error_message:
                product = df.loc[row_index].to_dict()
                product['expiry_date_form'] = expiry_raw
                return render_template(
                    'product_detail.html',
                    product=product,
                    error=error_message,
                    success=None
                )

            df.at[row_index, 'product_name'] = product_name
            df.at[row_index, 'quantity_stock'] = quantity_stock
            df.at[row_index, 'minimum_stock_level'] = minimum_stock_level
            df.at[row_index, 'total_revenue'] = total_revenue
            df.at[row_index, 'expiry_date'] = expiry_date
            save_inventory_df(df)

            return redirect(url_for('product_detail', product_id=product_id, message='Product updated successfully.'))

        product = df.loc[row_index].to_dict()
        product['expiry_date_form'] = parse_expiry_for_form(product.get('expiry_date'))
        return render_template(
            'product_detail.html',
            product=product,
            error=None,
            success=request.args.get('message')
        )
    except Exception as e:
        return render_template('error.html', error=f"Error loading product details: {str(e)}")


@app.route('/inventory/add', methods=['GET', 'POST'])
def add_product():
    """Add a new product to inventory."""
    try:
        df = load_inventory_df(create_if_missing=True)

        next_product_id = 1
        if not df.empty:
            next_product_id = int(df['product_id'].max()) + 1

        if request.method == 'POST':
            product_id_raw = request.form.get('product_id', '').strip()
            product_name = request.form.get('product_name', '').strip()
            quantity_stock_raw = request.form.get('quantity_stock', '').strip()
            minimum_stock_raw = request.form.get('minimum_stock_level', '').strip()
            total_revenue_raw = request.form.get('total_revenue', '').strip()
            expiry_raw = request.form.get('expiry_date', '').strip()

            error_message = None

            try:
                product_id = int(product_id_raw) if product_id_raw else next_product_id
                if product_id <= 0:
                    raise ValueError
            except ValueError:
                if not error_message:
                    error_message = "Product ID must be a positive integer."

            if not error_message and product_id in set(df['product_id'].tolist()):
                error_message = f"Product ID {product_id} already exists."

            if not error_message and not product_name:
                error_message = "Product name is required."

            try:
                quantity_stock = int(quantity_stock_raw)
                if quantity_stock < 0:
                    raise ValueError
            except ValueError:
                if not error_message:
                    error_message = "Quantity stock must be a non-negative integer."

            try:
                minimum_stock_level = int(minimum_stock_raw)
                if minimum_stock_level < 0:
                    raise ValueError
            except ValueError:
                if not error_message:
                    error_message = "Minimum stock level must be a non-negative integer."

            try:
                total_revenue = float(total_revenue_raw)
                if total_revenue < 0:
                    raise ValueError
            except ValueError:
                if not error_message:
                    error_message = "Total revenue must be a non-negative number."

            expiry_date = parse_expiry_to_storage(expiry_raw)
            if not error_message and expiry_date is None:
                error_message = "Expiry date must be a valid date."

            form_data = {
                'product_id': product_id_raw,
                'product_name': product_name,
                'quantity_stock': quantity_stock_raw,
                'minimum_stock_level': minimum_stock_raw,
                'total_revenue': total_revenue_raw,
                'expiry_date': expiry_raw
            }

            if error_message:
                return render_template(
                    'add_product.html',
                    error=error_message,
                    success=None,
                    next_product_id=next_product_id,
                    form_data=form_data
                )

            new_row = pd.DataFrame([{
                'product_id': product_id,
                'product_name': product_name,
                'quantity_stock': quantity_stock,
                'minimum_stock_level': minimum_stock_level,
                'total_revenue': total_revenue,
                'expiry_date': expiry_date
            }])

            df = pd.concat([df, new_row], ignore_index=True)
            save_inventory_df(df[INVENTORY_COLUMNS])

            return redirect(url_for('product_detail', product_id=product_id, message='Product added successfully.'))

        return render_template(
            'add_product.html',
            error=None,
            success=None,
            next_product_id=next_product_id,
            form_data={
                'product_id': str(next_product_id),
                'product_name': '',
                'quantity_stock': '',
                'minimum_stock_level': '',
                'total_revenue': '',
                'expiry_date': ''
            }
        )
    except Exception as e:
        return render_template('error.html', error=f"Error adding product: {str(e)}")

@app.route('/predict', methods=["GET", "POST"])
def predict():
    """Handle prediction requests with improved error handling"""
    if request.method == "POST":
        try:
            # Extract input data from the request
            data = request.get_json()
            if not data:
                return jsonify({
                    "success": False,
                    "error": "No data provided"
                }), 400
            
            quantity1 = float(data.get('quantity1', 0))
            quantity2 = float(data.get('quantity2', 0))
            quantity3 = float(data.get('quantity3', 0))

            # Validate input data
            if quantity1 < 0 or quantity2 < 0 or quantity3 < 0:
                return jsonify({
                    "success": False,
                    "error": "Quantities must be non-negative"
                }), 400

            # Try to use the trained model first
            if model is not None and hasattr(model, 'predict'):
                try:
                    raw_input = np.array([[quantity1, quantity2, quantity3]], dtype=float)

                    # If scaler is available, transform sequence values for LSTM-like models.
                    if model_scaler is not None:
                        scaled_sequence = model_scaler.transform(
                            np.array([[quantity1], [quantity2], [quantity3]], dtype=float)
                        ).reshape(1, 3, 1)
                        prediction_output = model.predict(scaled_sequence)

                        prediction_scalar = float(np.array(prediction_output).reshape(-1)[0])
                        prediction_value = float(
                            model_scaler.inverse_transform(np.array([[prediction_scalar]])).reshape(-1)[0]
                        )
                    else:
                        try:
                            prediction_output = model.predict(raw_input)
                        except Exception:
                            prediction_output = model.predict(raw_input.reshape(1, 3, 1))
                        prediction_value = float(np.array(prediction_output).reshape(-1)[0])

                    history_entry = _sanitize_history_entry({
                        'timestamp': datetime.utcnow().isoformat(),
                        'input': [quantity1, quantity2, quantity3],
                        'prediction': prediction_value,
                        'method': 'Model Prediction',
                        'actual': None,
                        'accuracy': None
                    })
                    if history_entry:
                        append_prediction_history(history_entry)

                    return jsonify({
                        "success": True,
                        "prediction": float(prediction_value),
                        "method": "Model Prediction",
                        "history_entry": history_entry
                    })
                except Exception as model_error:
                    print(f"Model prediction failed: {str(model_error)}")
                    # Fall back to simple prediction
                    pass

            # Fallback to simple prediction
            prediction_value = simple_prediction(quantity1, quantity2, quantity3)
            if prediction_value is not None:
                history_entry = _sanitize_history_entry({
                    'timestamp': datetime.utcnow().isoformat(),
                    'input': [quantity1, quantity2, quantity3],
                    'prediction': prediction_value,
                    'method': 'simple_weighted_average',
                    'actual': None,
                    'accuracy': None
                })
                if history_entry:
                    append_prediction_history(history_entry)

                return jsonify({
                    "success": True,
                    "prediction": float(prediction_value),
                    "method": "simple_weighted_average",
                    "history_entry": history_entry
                })
            else:
                return jsonify({
                    "success": False,
                    "error": "Failed to make prediction"
                }), 500

        except ValueError as e:
            return jsonify({
                "success": False,
                "error": f"Invalid input data: {str(e)}"
            }), 400
        except Exception as e:
            print(f"Prediction error: {str(e)}")
            return jsonify({
                "success": False,
                "error": f"Failed to make prediction: {str(e)}"
            }), 500

    elif request.method == "GET":
        return render_template("prediction.html")


@app.route('/api/prediction-history', methods=['GET', 'DELETE'])
def prediction_history_api():
    """Get or clear prediction history."""
    try:
        if request.method == 'GET':
            history = load_prediction_history(create_if_missing=True)
            return jsonify({
                'success': True,
                'history': history
            }), 200

        save_prediction_history([])
        return jsonify({
            'success': True,
            'message': 'Prediction history cleared.'
        }), 200
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Failed to process prediction history: {str(e)}'
        }), 500

@app.route('/analytics')
def sales_analytics():
    """Display sales analytics with improved error handling"""
    try:
        # Check if data file exists
        if not os.path.exists(app.config['DATA_PATH']):
            return render_template('error.html', 
                                 error="Data file not found. Please upload a CSV file first.")
        
        # Load data from CSV file
        data = pd.read_csv(app.config['DATA_PATH'])
        
        # Calculate total sales and average order value
        total_sales = float(data["total_revenue"].sum())
        average_order_value = float(data["total_revenue"].mean())

        # Find top 5 selling and bottom 5 selling products based on quantity_stock
        # Since we don't have quantity_sold, we'll use quantity_stock as a proxy
        top_selling_products = data.nlargest(5, "quantity_stock")
        bottom_selling_products = data.nsmallest(5, "quantity_stock")

        # Convert DataFrames to dictionaries and ensure JSON serializable
        top_selling_dict = []
        for _, row in top_selling_products.iterrows():
            top_selling_dict.append({
                'product_id': int(row['product_id']),
                'product_name': str(row['product_name']),
                'quantity_stock': int(row['quantity_stock']),
                'total_revenue': float(row['total_revenue'])
            })

        bottom_selling_dict = []
        for _, row in bottom_selling_products.iterrows():
            bottom_selling_dict.append({
                'product_id': int(row['product_id']),
                'product_name': str(row['product_name']),
                'quantity_stock': int(row['quantity_stock']),
                'total_revenue': float(row['total_revenue'])
            })

        # Create sales trend plot
        try:
            fig, ax = plt.subplots(figsize=(12, 6))
            ax.plot(range(len(data)), data['total_revenue'], marker='o', linestyle='-', linewidth=2, markersize=4)
            ax.set_title('Revenue Trend by Product', fontsize=16, fontweight='bold')
            ax.set_xlabel('Product Index', fontsize=12)
            ax.set_ylabel('Total Revenue', fontsize=12)
            ax.grid(True, alpha=0.3)
            ax.set_facecolor('#f8f9fa')
            fig.patch.set_facecolor('white')
            fig.tight_layout()

            # Save the plot to a static file
            sales_trend_file_path = "static/sales_trend.png"
            fig.savefig(sales_trend_file_path, dpi=300, bbox_inches='tight', facecolor='white')
            plt.close()
        except Exception as e:
            print(f"Error creating sales trend plot: {e}")

        return render_template('analytics.html', 
                             total_sales=total_sales,
                             average_order_value=average_order_value,
                             top_selling_products=top_selling_dict,
                             bottom_selling_products=bottom_selling_dict)
    except Exception as e:
        print(f"Analytics error: {str(e)}")
        return render_template('error.html', error=f"Error loading analytics: {str(e)}")

@app.route('/train', methods=['POST'])
def train_model():
    """Train the prediction model"""
    try:
        from Prediction import main as train_prediction_model
        print("Starting model training process...")
        success = train_prediction_model()
        
        if success:
            # Reload the model
            global model, model_scaler
            model, model_scaler = load_trained_model()
            if model is not None:
                return jsonify({
                    "success": True,
                    "message": "Model trained successfully!"
                }), 200
            else:
                return jsonify({
                    "success": False,
                    "error": "Model training completed but failed to load the model."
                }), 500
        else:
            return jsonify({
                "success": False,
                "error": "Model training failed. Check the logs for details."
            }), 500
    except Exception as e:
        print(f"Training error: {str(e)}")
        return jsonify({
            "success": False,
            "error": f"Error training model: {str(e)}"
        }), 500

@app.route('/api/inventory-summary')
def inventory_summary():
    """API endpoint for inventory summary"""
    try:
        print(f"Checking for data file at: {app.config['DATA_PATH']}")
        
        if not os.path.exists(app.config['DATA_PATH']):
            print("Data file not found, returning default metrics")
            return jsonify({
                "metrics": {
                    "total_products": 0,
                    "low_stock_count": 0,
                    "average_stock_level": 0,
                    "total_stock_value": 0,
                    "near_expiry_count": 0,
                    "total_revenue": 0,
                    "average_order_value": 0
                },
                "message": "No data file found. Please upload a CSV file first."
            }), 200
        
        print("Data file found, generating report...")
        report = generate_inventory_report(app.config['DATA_PATH'])
        
        if report:
            print(f"Report generated successfully: {report}")
            return jsonify(report)
        else:
            print("Failed to generate report")
            return jsonify({
                "metrics": {
                    "total_products": 0,
                    "low_stock_count": 0,
                    "average_stock_level": 0,
                    "total_stock_value": 0,
                    "near_expiry_count": 0,
                    "total_revenue": 0,
                    "average_order_value": 0
                },
                "error": "Failed to generate report"
            }), 200
    except Exception as e:
        print(f"Error in inventory summary: {str(e)}")
        return jsonify({
            "metrics": {
                "total_products": 0,
                "low_stock_count": 0,
                "average_stock_level": 0,
                "total_stock_value": 0,
                "near_expiry_count": 0,
                "total_revenue": 0,
                "average_order_value": 0
            },
            "error": str(e)
        }), 200

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
    
