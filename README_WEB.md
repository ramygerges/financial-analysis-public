# Financial Analysis Web Interface

A Flask-based web interface for managing and viewing financial analysis data.

## Features

### 🎯 **Admin Commands Interface**
- Execute populate scripts for specific tickers
- Choose between annual and quarterly periods
- Real-time feedback on command execution
- Automatic company creation if not exists

### 📊 **Financial Metrics Viewer**
- Browse all companies in the database
- View comprehensive financial metrics
- Detailed company analysis with tabs for:
  - Financial Metrics (PE Ratio, ROE, ROIC, etc.)
  - Balance Sheets
  - Income Statements
  - Cash Flow Statements

### 🎨 **Modern UI**
- Bootstrap 5 responsive design
- Font Awesome icons
- Clean, professional interface
- Mobile-friendly layout

## Setup Instructions

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Environment Variables
Make sure your `.env` file contains:
```env
DB_HOST=your_database_host
DB_USER=your_database_user
DB_PASSWORD=your_database_password
DB_NAME=your_database_name
FINANCIAL_MODELING_PREP_API_KEY=your_api_key
FLASK_SECRET_KEY=your_secret_key_for_flask
FLASK_PORT=5001
```

### 3. Run the Application
```bash
python app.py
```

The application will be available at `http://localhost:5001`

## Usage

### Executing Commands
1. Navigate to "Execute Commands" in the sidebar
2. Enter a ticker symbol (e.g., AAPL, MSFT, GOOGL)
3. Select period (Annual or Quarterly)
4. Click "Execute Command"
5. The system will:
   - Create/find the company
   - Fetch all financial statements
   - Calculate financial metrics
   - Store everything in the database

### Viewing Metrics
1. Navigate to "View Metrics" in the sidebar
2. Select a company from the dropdown
3. View summary metrics and key ratios
4. Click "View Details" for comprehensive analysis
5. Use tabs to switch between different statement types

## File Structure

```
financial-analysis/
├── app.py                          # Main Flask application
├── requirements.txt                # Python dependencies
├── templates/                      # HTML templates
│   ├── base.html                   # Base template with navigation
│   ├── index.html                  # Dashboard
│   ├── admin_commands.html         # Command execution interface
│   ├── admin_metrics.html          # Metrics selection interface
│   └── company_metrics_detail.html # Detailed company analysis
├── models/                         # Database models (existing)
├── financial_statements_controller.py  # Business logic (existing)
└── financial_modeling_prep_api.py      # API integration (existing)
```

## API Endpoints

- `GET /` - Dashboard
- `GET/POST /admin/commands` - Execute populate commands
- `GET/POST /admin/metrics` - View financial metrics
- `GET /admin/metrics/<company_id>` - Detailed company analysis

## Security Notes

- The web interface is designed for admin use
- Consider adding authentication for production use
- API keys and database credentials should be kept secure
- The interface runs on localhost by default

## Troubleshooting

### Common Issues

1. **Database Connection Error**
   - Check your `.env` file configuration
   - Ensure MySQL server is running
   - Verify database credentials

2. **API Key Issues**
   - Verify your Financial Modeling Prep API key
   - Check API rate limits

3. **Template Errors**
   - Ensure all template files are in the `templates/` directory
   - Check for proper Jinja2 syntax

### Development

To run in development mode with auto-reload:
```bash
export FLASK_ENV=development
python app.py
```

## Next Steps

Potential enhancements:
- Add user authentication
- Implement data export functionality
- Add charts and graphs
- Create comparison tools
- Add data validation and error handling
- Implement caching for better performance
