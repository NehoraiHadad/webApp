// DB Service - handles all database operations
export class DBService {
    static async updatePanel(panelData) {
        const response = await fetch(`${panelData.dcim_id}/edit`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Accept': 'application/json'
            },
            body: JSON.stringify(panelData)
        });

        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.error || `Database error: ${response.status}`);
        }

        if (!data.success) {
            throw new Error(data.error || 'שגיאה בשמירת הנתונים');
        }

        return data;
    }

}
